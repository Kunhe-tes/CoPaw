# 旧版定时任务退役详细设计

Status: phase-2-implemented

## 目标与范围

存量任务迁移完成后，由发布负责人决定停旧时点。分两次交付。

1. **剥离入口和运行。** 关闭旧任务管理、调度和迁移执行入口，停止旧运行时，新版任务和仍在使用的业务接口继续提供服务。旧队列和旧在途可放弃，无需逐条对账或等待结束。
2. **删除旧实现。** 第一步行内验收通过后，清理已断开的实现、专用配置、测试和文档。

两步都保留 `swe_cron_jobs` 的结构、当前投影写入、Monitor 同步写入和仍在使用的读取契约。原生新版任务继续投影，迁入任务继续跳过回写。保留 `swe_cron_executions`、迁移登记、历史会话及报告。数据归档、旧表改造和物理删除属于独立事项。

基线为 `v1.0.0` 的 `eadf95e8c`，已包含 Worker 占用清理。沿用 [批调度 ADR](../../docs/adr/0010-independent-cron-scheduling-service-owns-batch-dispatch.md) 的 Scheduler 派发归属、SWE 执行归属、独立容量巡检和共享锁原则。此次替换 ADR 中启用旧循环、使用旧回调的运行方式。原绑定、迁入行为与兼容写入口径见 [存量迁移](../../docs/deployment/cron_selected_migration.md) 和 [运行时解耦](../../docs/deployment/cron_runtime_decoupling.md)。

## 第一步　剥离入口和运行

### 1. Console 与外部 API

| 入口 | 切换行为 |
| --- | --- |
| 旧任务页 `/cron-jobs`、旧批看板 `/monitor/cron-batch-dispatch`、渠道迁移页 `/channel-cron-migration` | 撤下导航和页面路由。保留新版任务页和新版批看板。 |
| 聊天任务列表、状态轮询、编辑、启停、立即运行、删除、标读 | 使用 Scheduler 管理列表与既有批量运行状态接口。保留 cursor 遍历、当前工作区身份、请求取消、失败时保留已知状态、操作后的刷新规则。 |
| 报告页、快照报告和聊天文件预览 | 复用现有任务来源解析与标读入口，统一发起 Scheduler 标读。已有可信任务上下文时使用该身份。只有任务 ID 时，用当前租户、来源和 Agent 访问新版详情，验证归属后再标读。无法确认时保留报告浏览能力，标读明确失败。 |
| 外部列表和管理 | 旧 `GET /api/external/cron/jobs` 或用于只读列表的 `GET /api/cron/jobs` 切到 Scheduler `GET /api/scheduler/external/cron/jobs`，仍返回数组。管理调用切到 `/api/scheduler/cron/jobs`，列表按游标分页，创建使用 `request_id`、`spec` 和 `operation` 契约。所有旧 Agent-scoped 管理路径随旧任务管理入口撤下。 |
| 外部失败补跑 | 旧 Monitor `POST /api/monitor/subtasks/executions/rerun-failed` 的平台调用方切到 Scheduler `POST /api/scheduler/cron/failure-reruns`，以 `source_id` 提交，按 `call_id` 查进度。 |

新版列表校验完整任务身份。仍带 `management_owner=legacy` 的迁入会话按当前身份下的新版任务 ID 和会话绑定识别。历史会话仍可访问，已删除或退役的任务从可操作的任务列表移除。新版列表失败时保留已知记录，暂停依赖最新归属的写操作。先切掉聊天、报告和会话过滤对 `/migrations/ownership` 的运行依赖，再撤查询入口。

对外数组查询显式传 `X-Tenant-Id`、`X-Source-Id`，省略 `X-Agent-Id` 时查 `default`。管理查询和写入沿用新版网关身份契约。保留 Workflow 查询和发布的原 URL、鉴权、状态码和响应结构。

代码入口见 `console/src/layouts/MainLayout/index.tsx`、`console/src/layouts/sidebarNavigation.tsx`、`console/src/pages/Monitor/index.tsx`、`console/src/api/modules/cronTaskSources.ts`、`console/src/api/modules/cronRuntime.ts`、`console/src/stores/chatTaskSourceStore.ts`、`console/src/pages/Chat/sessionApi/taskSessions.ts`、`console/src/pages/ReportView/` 和 `console/src/components/agentscope-chat/FilePreviewModal/useCronReportRead.ts`。外部契约见 [只读列表](../../docs/deployment/cron_external_query.md)、[任务管理](../../docs/integrations/zhituo-scheduler-cron-api-v1.md) 和 [失败补跑](../../docs/integrations/cron-daily-failure-rerun.md)。

### 2. SWE 旧管理、执行和工作区恢复

- 从 `src/swe/app/crons/api.py` 独立注册 Workflow 绑定的 GET、PUT。检查主路由和已有 Agent-scoped 路由上的绑定路径，原有调用地址继续可用。沿用独立的 `WorkflowConfigStore`、来源管理员检查和现有数据模型。
- 撤下旧任务管理路由、旧分发和批操作、旧文件只读列表，以及 `src/swe/app/routers/internal.py` 中旧的 `/cron/callback`、`/cron/register-missing-jobs`、`/cron/refresh-external-jobs`。后两个入口可重新注册或刷新旧平台定时器，必须和回调一起关闭。保留同文件的其他内部 API，保留新版 `/internal/cron/managed/*` 执行入口。
- 从 Workspace 服务注册解挂 `CronManager` 和 `JsonJobRepository`，工作区启动、重载、多实例冷启动都停止读取旧任务并注册定时器。配置监听保留 channel 更新，系统 Cron 保留独立的 workspace refresh、心跳、梦境、会话裁剪和归档维护。切断 `task_scheduler.py` 中旧文件会话清理分支，包括当前在 manager 缺席时调用的备用路径。
- 通知 worker 仅处理新版执行，继续根据历史记录的新版归属和运行快照发送。Monitor 现有领取 API 增加向后兼容的可选限定，仅由切换后的 SWE worker 请求新版执行。限定在 SQL 领取候选阶段生效，按执行归属判断，排除缺少归属或归属无法解析的历史。沿用现有旧表关联、来源路由、锁和状态回写，现有不带限定的调用保留原行为。停旧后已领取的旧通知允许放弃，无须补发。

重点文件为 `src/swe/app/workspace/workspace.py`、`src/swe/app/workspace/service_factories.py`、`src/swe/app/agent_config_watcher.py`、`src/swe/app/source_system_config/task_scheduler.py`、`src/swe/app/crons/notification_worker.py`、`monitor/src/monitor/app/routers/sync.py` 和 `monitor/src/monitor/app/services/cron/notification_service.py`。共享执行器、Workflow 引擎、凭据能力和报告发送继续服务新版。

### 3. Scheduler 旧派发与共享 Worker

1. 把模型池策略解析、scope 租约、有效 Worker 取值、容量更新与巡检从旧派发入口拆开，继续用现有策略、容量和租约记录。新版后台独立启动周期巡检，挂在共库连接生命周期内，先停后台再关连接。只关闭旧派发循环仍须保有自主调容、跨时段基准、动态降容和空闲回基准。
2. 切换后的新版 Worker 占用及调容反馈只读新版活动执行。沿用现有计入占位的状态、异步子任务等待及直达任务排除规则。在领取事务中仍先锁 scope 行，再核算占位和接受运行。旧 `claimed`、`acknowledged`、`dispatched` 意图不派发，也不参与新版占位、反馈或空闲判断。旧行留存在库内，无须清空或改状态。
3. 撤下旧 Scheduler `POST /api/scheduler/cron/callback`、`POST /api/scheduler/cron/execution`、旧批失败及重试接口、旧父批次 run-state 接口。应用启动停止初始化旧 run-state 和启动旧派发循环。保留普通、批量、系统任务的平台新版回调，以及新版批内重试和当日失败补跑。
4. 新版 Worker 占用明细去掉旧分支，清理预览和提交只处理新版执行。滚动发布期间保持现有 `{managed, legacy}` 响应外形，`legacy` 固定为空。新版服务收到带旧目标的过期确认时拒绝旧目标，避免把旧页面的清理确认当成有效新版操作。新版清理继续校验来源、管理权限和预览到提交间的状态变化。保留新看板 Worker 趋势、容量和批历史。

执行入口见 `scheduler/src/scheduler/app/_app.py` 和 `scheduler/src/scheduler/app/routers/__init__.py`。共享能力见 `scheduler/src/scheduler/app/services/cron/scheduling_service.py`、`capacity_claim.py`、`managed/runtime.py`、`managed/capacity.py`、`managed/feedback.py`。占用和清理见 `monitor/src/monitor/app/services/cron/managed_board_occupancy.py`、`scheduler/src/scheduler/app/services/cron/managed/worker_cleanup.py` 和 `console/src/pages/Monitor/ManagedBatchDispatch/WorkerOccupants.tsx`。

### 4. 迁移工具与 Monitor 保留边界

- 停旧时关闭 Scheduler 的存量迁移提交、确认和重试，以及 SWE 的 `migration-snapshot`、`migration-stop-legacy`。移除渠道迁移页。历史迁移记录留存，`migration_policy.imported_binding`、迁入历史标读、原会话删除保护和投影豁免继续运行。凭据迁移接口在独立路由，按现有用途保留。
- Monitor 逐条撤旧批看板的列表、详情、Worker 旧接口，以及旧预热和旧失败重跑。保留同一 router 下的任务统计、历史查询、报表和导出。保留 Monitor 旧表同步写、异步结算、通知领取和对外最近执行子任务数。独立的按技能查旧表兼容入口随旧表查询保留。
- 保留 Scheduler 的旧表投影和创建 ID 冲突检查、Monitor 的旧表建表/升级及 Scheduler 结构就绪检查。线上验收分别以原生新版和迁入任务验证这两种写入规则。

涉及 `scheduler/src/scheduler/app/routers/selected_cron_migration.py`、`src/swe/app/crons/selected_migration_api.py`、`scheduler/src/scheduler/app/services/cron/managed/migration_policy.py`、`projection.py`、`operations.py`、`schema.py`、`monitor/src/monitor/app/routers/cron.py`、`warmup.py`、`subtask.py`、`sync.py`。

### 5. 发布顺序与回退

1. **先发布兼容准备。** 独立注册 Workflow 路由，发布 Monitor 通知领取的可选限定，确保 Scheduler 新版路由已经可用。发布只走 Scheduler 的 Console 调用，完成外部只读、管理和补跑调用切换。迁移页面可独立保留到切换时点。
2. **按切换窗口退出旧运行。** 负责人确认结束存量迁移后，先停旧入口流量、旧 Scheduler 自动派发和旧 SWE 回调消费，再启动或切流到只运行新版的版本。可用现有旧派发开关停止旧 Scheduler 循环，或在切换窗口退出旧实例。开关只影响相应的旧循环，回调、手动运行和 SWE 启动恢复仍需要分别隔离。多实例滚动期间，只有在全部可运行旧派发的实例退出或关闭旧循环后，才能排除旧占位并启用新版单独计量。网关拦截平台旧回调之外，还要覆盖内部直连和滚动期间残留旧实例。外部定时器由负责人清理，平台仍传旧回调的请求不得触发业务。
3. **保留回退参照。** 保留上一个制品和网关规则。切换后如单个新版组件异常，优先回退该组件至兼容准备版本，同时维持停旧的流量和进程隔离。恢复整个旧运行时可能再次注册定时器或领取已放弃的任务，需独立授权。切换前已经开始、已经产生的外部业务操作无法靠撤路由撤销。

## 第二步　删除已断开的实现

第一步预发布及行内验收通过后，删除旧管理页、旧批看板、迁移表单和客户端、旧路由及其专用模型、`CronManager`、JSON 任务仓库运行实现、旧回调、旧批队列与运行控制、迁移执行器、预热、旧重跑和仅测这些行为的测试。同步清理仅供旧路径使用的启动配置、文档和部署验证脚本。

在删除每个模块前核对调用链。旧模块中的共享容量、Workflow、执行器、凭据、通知和会话算法以新版入口为保留条件。保留 Monitor 同步和报表逻辑、旧表 DDL 与兼容查询、迁入判定及历史数据。此阶段可在发布确认后收缩 Worker 清理契约的空 `legacy` 字段，Console 和 Scheduler 仍以兼容方式交付。

当前工作区已移除第一步断开的管理页面、SWE 任务管理与文件仓库、旧派发、任务迁移工具和 Monitor 旧运维入口。新版容量服务和报表保留原策略与历史契约。旧批调度表已从应用初始化和新库 DDL 中移除，存量表和历史记录仍保留。Worker 清理响应继续提供空的 legacy 字段，兼容现有客户端。

## 验收与测试

| 验收面 | 场景和通过条件 | 回归入口 |
| --- | --- | --- |
| 旧入口与重启 | 从网关和服务直连请求旧普通回调、旧批回调、手动运行、注册刷新、迁移提交及旧重跑，旧执行数和旧队列消费均不增加。重启 SWE 工作区和 Scheduler 后，旧定时器未恢复。 | 服务真实应用路由注册测试、`tests/unit/scheduler/test_managed_cron_runtime_lifecycle.py`、`tests/unit/app/test_system_cron_legacy_cutoff.py`。 |
| 新版运行与并发 | 普通和批任务、批内重试、当日失败补跑、系统任务和回检正常。两实例同池并发遵守上限。旧队列残留不占新版容量。仅新版负载也会动态调容，空闲回基准。Worker 清理只处理预览确认过的新版在途。 | `tests/unit/scheduler/test_managed_cron_callbacks_api.py`、`tests/unit/scheduler/test_managed_cron_capacity_dispatch.py`、`tests/unit/scheduler/test_managed_cron_capacity.py`、`tests/unit/scheduler/test_worker_cleanup.py`。行内补共享库多实例验证。 |
| 任务列表、报告和会话 | 迁入、新建、历史和已删除任务均覆盖。核对原会话可访问、报告标读和轮询只打新版接口。新版列表暂时失败时，已有会话保持可见。旧深链关停，新页可达。 | `console/src/stores/chatTaskSourceStore.test.ts`、`console/src/api/modules/cronTaskSources.test.ts`、`console/src/pages/Chat/sessionApi/taskSessions.test.ts`、`console/src/components/agentscope-chat/FilePreviewModal/useCronReportRead.test.tsx`。真实 Chromium 108/360 和当前浏览器验证，覆盖适用的 `hideMenu=true`。 |
| 兼容接口和表行为 | Workflow 原 GET、PUT 与权限正常。原生新版创建、编辑、启停、暂停批次、日期变更和删除按原规则投影。迁入任务不回写，删除保护原会话。Monitor 同步写、结算、报表、子任务计数及新版通知正常。 | `tests/unit/app/test_cron_workflow_config.py`、`tests/unit/app/test_cron_notification_worker.py`、`tests/unit/monitor/test_cron_notification_service.py`、`tests/unit/monitor/test_cron_latest_subtask_count.py`、`tests/unit/scheduler/test_managed_cron_management.py`。 |
| 第二步清理 | 复跑第一步验收。用实际应用路由表、启动注册和依赖引用检查确认已停用的旧实现不再装配，共享能力仍有明确所有者。 | 沿用第一步的生产入口回归，专用旧测试随实现清理。 |

定向测试使用项目虚拟环境。没有直接验证行内网关、调度平台和外部调用流量的能力时，在发布验收记录中明确这些待核实项。

## 数据确认后的过滤清理

2026-12-25 对现库做只读核对：`swe_cron_jobs_v2.management_owner` 全量为 `scheduler`（81,739 条）；`swe_cron_execution_runs.protocol` 全量为 `scheduler_managed_v1`（510,026 条）；`swe_cron_executions` 中非 `scheduler` 且仍满足待通知条件的记录为 0。旧执行历史仍有 18 万余条，未删除。

据此移除版本与归属判断：定义查询不再检查 `management_owner='scheduler'`（父任务存在性仍以主键列判定）；执行查询、Python 执行链路以及人工回填 SQL 不再检查 `scheduler_managed_v1`；Monitor 通知领取移除 `managed_only` 字段及其 SQL/Python 过滤。SWE 由已受理的托管执行上下文启用冻结 B3 追踪值。Scheduler 继续写入 `protocol` 和 `callback_protocol`，供滚动发布期间的旧消费者读取。`swe_cron_executions` 的历史数据、迁移登记和迁入已读补标保留；历史关联中基于 `management_owner` 的额外完整性校验不在本次清理范围内。新库 DDL 的 `management_owner` 默认值改为 `scheduler`，存量部署需单独修改列默认值。
