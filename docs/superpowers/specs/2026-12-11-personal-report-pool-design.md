---
title: 个人报告池与批任务结束口径设计
status: accepted
date: 2026-12-11
---

# 个人报告池与批任务结束口径设计

## 1. 目标与范围

新增独立的个人报告池，承接来自外部"客户个人报告任务表"的调度，并调整批任务结束口径与看板展示。

| 能力 | 现状 | 本设计 |
| --- | --- | --- |
| 批任务收敛 | 主任务 + 全部子任务（list/plan）终态才收敛 | 主任务 + `task_type='list'` 子任务终态即收敛；plan 不参与 |
| plan 状态 | 由 monitor 的 sync 轮询外部接口补状态，并参与批任务收敛 | 仍由外部写行、monitor 补状态，但只供报告池和索引使用 |
| 报告调度 | 无 | 新增个人报告池：入队、按 `job_level > 入队时间` 调度、并行度调控、失败重试 |
| 结果索引 | list/plan 均在批任务收敛时批量写入 | list 收敛时写；Monitor 在同步 plan 状态后直接写入报告索引 |
| 看板 | 成员行显示"主任务状态 + 子任务状态" | 子任务状态改为"列表状态"，新增"报告状态"列与报告详情 |
| 池视图 | 无 | worker 占用区域顶部新增"个人报告池" Tab |

**服务职责**

| 服务 | 负责 |
| --- | --- |
| Scheduler | 入队 API、入队表/执行表、调度循环、并行度复用、自动/手动重试 |
| Monitor | subtask 状态补全、报告池状态回填、批任务收敛 SQL 调整、plan 索引写入、看板报告状态查询、生成报告打开链接 `report_url` |
| Console | 成员列、报告详情与往期结果、成员级/批次级重试、个人报告池视图 |
| 外部系统 | 提供统一调度接口（返回 `task_id`）、执行报告并写 plan 行 |

## 2. 数据模型

入队表只增不改，保存外部入队的原始登记；执行表由 scheduler 展开并更新状态。两表分离的原因是：入队请求一条记录含客户列表，执行表按客户与尝试展开；`job_level` 与入队时间以入队时登记为准，不能被调度状态改写；重试只膨胀执行表。

### 2.1 入队表

```sql
CREATE TABLE IF NOT EXISTS swe_cron_report_pool_enqueues (
    id           BIGINT AUTO_INCREMENT PRIMARY KEY COMMENT '入队请求主键',
    request_id   VARCHAR(64) DEFAULT NULL COMMENT '调用方幂等号，可空',
    source_id    VARCHAR(64) NOT NULL DEFAULT '' COMMENT '来源 ID（分池维度）',
    trace_id     VARCHAR(64) NOT NULL COMMENT '主任务 trace_id',
    job_id       VARCHAR(64) NOT NULL COMMENT '批任务 job_id',
    skill_id     VARCHAR(64) NOT NULL DEFAULT '' COMMENT '报告技能 ID',
    sap_id       VARCHAR(64) NOT NULL DEFAULT '' COMMENT '客户经理编号',
    bbk          VARCHAR(64) NOT NULL DEFAULT '' COMMENT '分行号',
    job_level    TINYINT     NOT NULL DEFAULT 0 COMMENT '任务等级（入队时查询快照）',
    custs        JSON        NOT NULL COMMENT '客户列表 [{custUid, custName}]，custName 可空，外部注册时脱敏',
    accepted_count INT       NOT NULL DEFAULT 0 COMMENT '已展开客户数',
    duplicated_count INT     NOT NULL DEFAULT 0 COMMENT '重复客户数',
    skipped_count INT        NOT NULL DEFAULT 0 COMMENT '跳过客户数',
    enqueue_time DATETIME    NOT NULL COMMENT '入队时间（服务端写入）',
    created_at   DATETIME    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE KEY uk_enqueue_request (sap_id, source_id, request_id),
    KEY idx_enqueue_time (sap_id, source_id, enqueue_time)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='个人报告池入队表';
```

`request_id` 可空：为空时允许同一 trace 重跑再次入队；非空时做请求级幂等。

### 2.2 执行表

```sql
CREATE TABLE IF NOT EXISTS swe_cron_report_pool_tasks (
    id            BIGINT AUTO_INCREMENT PRIMARY KEY COMMENT '执行行主键',
    enqueue_id    BIGINT      NOT NULL COMMENT '所属入队请求',
    source_id     VARCHAR(64) NOT NULL DEFAULT '' COMMENT '来源 ID',
    trace_id      VARCHAR(64) NOT NULL COMMENT '主任务 trace_id',
    job_id        VARCHAR(64) NOT NULL COMMENT '批任务 job_id',
    skill_id      VARCHAR(64) NOT NULL DEFAULT '' COMMENT '报告技能 ID',
    job_level     TINYINT     NOT NULL DEFAULT 0 COMMENT '任务等级（入队快照）',
    sap_id        VARCHAR(64) NOT NULL DEFAULT '' COMMENT '客户经理编号',
    bbk           VARCHAR(64) NOT NULL DEFAULT '' COMMENT '分行号',
    custuid       VARCHAR(64) NOT NULL COMMENT '客户 ID',
    cust_name     VARCHAR(255) DEFAULT NULL COMMENT '客户脱敏名（外部注册时脱敏，可空）',
    enqueue_time  DATETIME    NOT NULL COMMENT '入队时间（继承入队表，排序用）',
    status        VARCHAR(16) NOT NULL DEFAULT 'queued'
                  COMMENT 'queued/dispatching/running/success/failed',
    attempt       INT         NOT NULL DEFAULT 1 COMMENT '第几次尝试',
    retry_kind    VARCHAR(16) NOT NULL DEFAULT 'auto' COMMENT 'auto/manual',
    task_id       VARCHAR(128) DEFAULT NULL COMMENT '统一调度接口返回的 task_id',
    dispatch_token CHAR(32) DEFAULT NULL COMMENT '当前领取令牌，用于隔离过期派发',
    index_synced  TINYINT(1)  NOT NULL DEFAULT 0 COMMENT 'plan 结果索引是否已写入',
    worker_feedback_used TINYINT(1) NOT NULL DEFAULT 0 COMMENT '终态容量反馈是否已消费',
    not_before_at DATETIME    DEFAULT NULL COMMENT '最早可调度时间',
    started_at    DATETIME    DEFAULT NULL COMMENT '开始调度时间',
    finished_at   DATETIME    DEFAULT NULL COMMENT '终态时间',
    error_type    VARCHAR(128) DEFAULT NULL COMMENT '错误类型',
    error_reason  VARCHAR(2048) DEFAULT NULL COMMENT '错误原因',
    created_at    DATETIME    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at    DATETIME    DEFAULT NULL,
    UNIQUE KEY uk_task_attempt (enqueue_id, custuid, attempt),
    KEY idx_pool_dispatch (sap_id, source_id, status, job_level DESC, enqueue_time),
    KEY idx_report_trace (sap_id, trace_id, job_id),
    KEY idx_index_pending (sap_id, index_synced, status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='个人报告池执行表';
```

`dispatching` 是领取后、调用外部接口前的占位状态，用于多实例抢占和崩溃恢复；看板归入"进行中"。

## 3. 入队接口（Scheduler）

```
POST /api/scheduler/cron/report-pool/enqueues
{
  "request_id": "可选幂等号",
  "source_id": "RMASSIST",
  "trace_id": "b3-...",
  "job_id": "job-123",
  "skill_id": "skill-abc",
  "sap_id": "000123",
  "bbk": "110",
  "custs": [
    {"custUid": "c1", "custName": "张*"},
    {"custUid": "c2", "custName": "李*"},
    {"custUid": "c3"}
  ]
}
→ 201 {"enqueue_id": 12, "accepted": 3, "duplicated": 0}
```

报告池入口面向外部调用方，不要求 `X-Tenant-Id`、`X-Source-Id`、`X-User-Id` 请求头。`source_id`、`sap_id`、`bbk` 等身份和业务上下文全部从请求体读取，`sap_id` 直接作为基础设施层 `tenant_id` 使用。服务端做格式校验并在所有查询、重试和索引关联中使用这些字段。部署边界负责限制入口网络访问，接口本身不把请求头当作身份来源。

`custs` 为对象列表，每项必填 `custUid`、可选 `custName`；`custName` 由外部注册方脱敏，服务端只存储与继承，不二次脱敏、不还原明文、不校验格式。`custs` 不能为空，`custUid` 为空或重复的项不展开（重复计 `duplicated`）。

内部逻辑：

1. `request_id` 非空且已存在时直接返回原结果并计 `duplicated`；
2. 查 `swe_cron_job_states.batch_follow_level` 作为 `job_level`，查不到记 0 并告警；
3. 写一条入队行，`enqueue_time = now`，`custs` 保留原始对象列表；
4. 按 `custs` 展开写执行行：`attempt=1`、`status='queued'`、`not_before_at=now`、继承 `job_level`、`enqueue_time` 与对应 `custName`（为空则 `cust_name` 留空）；
5. 展开在入队请求内同步完成，保证"入队即可见"；唯一键冲突的客户计入 `duplicated`。

## 4. 调度循环

新增独立后台循环 `ReportPoolDispatcher`，挂在 [scheduler 生命周期](../../../scheduler/src/scheduler/app/_app.py#L125) 的 managed 段内。

- **分池**：按 `source_id` 分池；
- **排序**：`job_level DESC, enqueue_time ASC`；
- **可调度**：`status='queued'` 且（`not_before_at IS NULL` 或已到）；
- **领取**：事务内锁定该池的 scope 租约与最新 capacity 快照，核对有效 worker 占位数后把行置 `dispatching`、写 `started_at` 并提交；HTTP 调用不放事务内；
- **调用**：按表字段调用外部统一接口，超时上限 1 分钟；成功写 `task_id` 与 `running`；接口返回明确失败或调用超时写 `failed`（超时记 `error_type='timeout'`），按自动重试规则进入重试；
- **外部接口**：统一调用客户经营方案接口。ST 基址为 `http://agentframework.paasst.cmbchina.cn`，生产基址为 `http://agentframework.paas.cmbchina.cn`，基址由部署配置注入，Scheduler 不在代码中写死环境选择。请求地址为 `/cust-business/cust/generate-html/retry-by-cust-skill`，方法为 `POST`，请求体映射为 `custUid=执行行.custuid`、`skillId=执行行.skill_id`、`sapId=执行行.sap_id`、`traceId=执行行.trace_id`、`forceRerun=true`。初次报告生成和自动/人工重试都使用 `forceRerun=true`，确保外部已有结果时继续生成本次尝试。外部响应必须是统一结构 `{code,msg,data}`；HTTP 状态码和业务 `code` 分别校验，业务 `code=200` 且 `data.taskId` 非空，并且 `data.custResultList` 中存在当前客户的结果项时，保存 `data.taskId` 并置为 `running`。其他业务码、缺少 `data.taskId` 或缺少当前客户结果项时，记录协议或业务失败并进入失败处理。`templateResultId`、当前客户的 `resultId` 等结果字段保存到执行记录或结算上下文，供报告链接和索引使用。`Content-Type` 固定为 `application/json`。
- **并行度**：完整复用现有模型池机制，scope 使用占位 `(source_id, 'report_pool', 'default')`：
  - 策略：[`swe_cron_dispatch_worker_strategy`](../../../monitor/src/monitor/app/database/schema.py#L587)（min/baseline/max、调整间隔、反馈窗口、错误率规则）；
  - 时间段策略：[`swe_cron_dispatch_model_worker_policy`](../../../monitor/src/monitor/app/database/schema.py#L572)；
  - 租约：[`swe_cron_dispatch_scope_leases`](../../../monitor/src/monitor/app/database/schema.py#L555)；
  - 容量快照：[`swe_cron_dispatch_worker_capacity`](../../../monitor/src/monitor/app/database/schema.py#L522)。
- **反馈**：新增 `ManagedReportCapacityFeedback`，从执行表按反馈窗口统计 success/failure/排队数，复用现有 `_match_error_rate_rule`、`_apply_worker_rule` 与 `_capacity_effective_workers` 决策算法写快照；
- **过滤**：模型池视图与模型池扫描排除 `provider_id='report_pool'` 的占位 scope，避免出现在模型池列表。

## 5. 状态回填与索引

Monitor 在现有 subtask 状态同步循环中处理报告池：

1. 外部状态查询结果写入 `swe_cron_subtasks`；
2. 按 `trace_id + task_id` 更新报告池运行行；
3. 状态映射：`SUC` → `success`；`FAIL/PART_SUC/TIMEOUT` → `failed`；没有报告池行时只更新普通子任务；
4. `success`：直接尝试写结果索引；plan 行暂时不可见时保留 `index_synced=0`；
5. 后续 Monitor 同步轮次补偿 `status='success' AND index_synced=0` 的报告任务。

实现：`report_task_id` 是报告池执行表主键，用它唯一定位报告池执行上下文。Monitor 在同一状态同步链路内读取报告池行、找到匹配的成功 plan 子任务，再取得 `execution_id`、`job_id`、`bbk_id` 与技能信息，将 `sap_id` 映射为结果索引的 `tenant_id`。结果索引写入复用现有幂等服务方法；正常处理与补偿处理均由 Monitor 本地调用，不经由跨服务 HTTP 通知。

## 6. 重试

| 类型 | 触发 | 新行 | 可调度时间 |
| --- | --- | --- | --- |
| 自动 | 状态回填为 `failed` 且 `attempt < 3` | `attempt+1`，`queued` | `now + 5 分钟` |
| 手动-成员级 | 看板成员报告详情"重试所有失败报告" | 该成员下每个最新失败报告各一行，`retry_kind='manual'`、`status='queued'` | `not_before_at=now`，进入统一报告池排队 |
| 手动-批次级 | 批次详情顶部"重试整批失败报告" | 该批任务所有成员下每个最新失败报告各一行，`retry_kind='manual'`、`status='queued'` | `not_before_at=now`，进入统一报告池排队 |

- 新行保留原 `job_level` 与 `enqueue_time`（排序按原值），只有 `not_before_at` 控制最早可调度时间；
- 自动尝试上限 3 行（`attempt` 1–3）。第 3 行失败后不再自动重试。人工重试沿用现有批调度逻辑，不受自动尝试上限约束，可以在持续失败时多次追加人工重试行；每次人工重试使用 `attempt + 1` 和 `retry_kind='manual'`。只有上一条最新记录为 `failed` 且不存在 `queued/dispatching/running` 记录时才允许追加，重复点击或已有执行中的尝试按 `skipped` 返回。
- 重试接口：

```
POST /api/scheduler/cron/report-pool/retry
{"trace_id": "...", "job_id": "..."}            # 成员级

POST /api/scheduler/cron/report-pool/retry-batch
{"sourceId": "RMASSIST", "sapId": "SAP001", "batchId": "batch-123"} # 批次级
```

返回 `{queued, skipped}`，重复点击按唯一键与最新状态去重。

重试接口只负责在事务中创建新的 `queued` 执行行，不直接调用外部接口。新行继续经过报告池的租约领取、容量校验、优先级排序和统一外部调用流程。`skipped` 至少区分“已有排队或执行中的尝试”“当前没有失败最新行”“目标不属于当前来源或租户”三类原因，详情弹窗和批次操作结果展示排队数与跳过数。

## 7. 报告状态与看板列

成员行聚合规则：按 `(trace_id, job_id)` 查执行表，对每个 `(custuid, skill_id)` 取 `id` 最大的最新行。

| 状态 | 判定 |
| --- | --- |
| 无报告 | 该成员没有任何执行行 |
| 进行中 | 存在 `queued/dispatching/running`（优先于"有失败"） |
| 有失败 | 无进行中，且最新行存在 `failed` |
| 已完成 | 所有最新行均为 `success` |

- 现有"状态 / 子任务"列中的子任务标签改为**列表状态**（`settled_status` 新语义即 list 收敛状态）；
- 新增"报告状态"列，只显示中文状态（无报告/进行中/已完成/有失败），不附数量；报告数量、失败数与重试次数在详情弹窗里展示；点击打开报告详情；前端可见文案全部使用中文，不出现英文状态枚举；
- 报告详情弹窗：
  - 最新结果列表：客户名（优先 `cust_name`，缺省显示 `custuid`）、客户 ID、技能、状态、`attempt`、重试次数、打开报告；
  - 「查看往期结果」按 `(trace_id, custuid, skill_id)` 展示历史尝试；
  - 顶部「重试所有失败报告」（成员级）；
  - 加载中显示加载指示；查询失败保留上一次成功数据并显示刷新提示；无结果显示“暂无报告”；往期为空显示“暂无历史结果”；筛选后无匹配显示“暂无符合条件的报告”；重试点击后立即禁用按钮并显示处理中，返回后显示排队数与跳过数。
- 批次详情顶部新增「重试整批失败报告」（批次级）。

### 7.1 打开报告

采用**新标签页打开**，不在看板里内嵌 iframe。原因：`reportView` 是独立入口（`AuthGuard` + `DynamicRenderProvider`），与财富工作台客户名单 `filename` 的打开方式一致；内嵌需要额外处理来源上下文与 postMessage 时序。

**链接由后端生成。** monitor 的报告详情接口返回 `report_url`，前端不自行拼接（dev 与生产的基址前缀不同，例如 `/console/reportView`）：

```
GET /api/monitor/report-pool/reports?trace_id=..&job_id=..
→ {
  "items": [{
    "custuid": "C001", "cust_nm": "张伟", "skill_id": "skill-abc",
    "status": "success", "attempt": 1, "retry_count": 0,
    "error_reason": null,
    "report_url": "https://host/console/reportView?templateId=1&resultId=plan-1&custUid=C001&custName=..&sapId=..&bbkOrgId=..&source=RMASSIST&hideMenu=true"
  }]
}
```

- 参数来源：`templateId`/`resultId` 取该客户最新成功 plan 的 `swe_cron_subtasks` 行；`custUid` 取同一行，`custName` 取执行行 `cust_name`（外部注册时已脱敏），缺省不传；`bbkOrgId` 取同一行；`sapId` 取池执行行；`source` 取当前看板来源；`hideMenu=true`；
- 前端点击后用 `window.open(url, "_blank", "noopener")` 打开；
- 无 `result_id` 的进行中/失败报告不返回 `report_url`，按钮禁用，只展示错误原因；
- 往期结果同样按每条历史尝试返回 `report_url`，有成功结果才可打开；
- 前端不渲染报告内容、不缓存报告页；登录态沿用现有 `AuthGuard`。

## 8. 个人报告池视图

在任务列表下方的 worker 区域顶部加 Segmented 切换「模型池 / 个人报告池」。个人报告池视图与现有 Worker 区域保持同构：左侧「当前报告池占用」、右侧「报告池变动」、底部「报告池策略」，两栏与策略面板沿用现有 `Worker 占用 / Worker 变动 / Worker 策略` 的布局与交互。可交互预览见 `.scratch/personal-report-pool/prototype/index.html`（`#report` 打开报告弹窗，`#pool` 直接进入个人报告池）。

| 区块 | 内容 |
| --- | --- |
| 左栏：当前报告池占用 | 进行中/排队中/超时重试的报告任务，列：客户、报告任务、时间、状态与尝试次数；`queued` 显示入队时间，`dispatching/running` 显示 `started_at`，没有开始时间时显示“未开始”；顶部技能筛选与刷新。加载中显示占位，空池显示“暂无排队或执行中的报告”，查询失败保留上次数据并提示刷新 |
| 右栏：报告池变动 | 按来源的容量行（有效并发/上限、决策原因）、区间内调整记录、分页 |
| 底部：报告池策略 | 时间段策略、min/baseline/max、错误率规则，编辑入口与现有策略面板一致 |

前端使用 antd 现有组件，兼容 Chromium 108；禁止依赖该版本不支持的 CSS/Web API。

### 8.1 容量反馈口径

报告池实现 `ManagedCapacityFeedback` 的同一组 `scopes/tick/summarize` 接口，但使用独立 scope `(source_id, 'report_pool', 'default')`，不与模型池的 `(source_id, provider_id, model_id)` 反馈混算。`scopes` 只返回存在 queued、dispatching 或 running 报告任务的报告池；`summarize` 在反馈窗口内统计：`queued` 为 pending，`dispatching` 为 claimed，`running` 为 running，已结算 `success` 为 success，已结算 `failed` 为 failure。成功和失败只统计已观察到外部终态的报告任务，`running`、未写入 plan 行和索引通知失败不计入错误率。`unused_only=true` 时只返回尚未被容量快照消费的终态行，并在成功写入容量快照后标记为已消费，避免同一结果重复影响调节。容量调整仍复用 `_match_error_rate_rule`、`_apply_worker_rule` 与 `_capacity_effective_workers`，只写报告池 scope 的快照；模型池列表和模型池扫描过滤该占位 scope。

## 9. 批任务结束口径调整（Monitor）

### 9.1 Monitor 当前行为与本次变更

当前 Monitor 的同步循环只读取状态为空的子任务，调用外部状态接口；超过 30 分钟的 pending 子任务兜底标记为 `TIMEOUT`，`SUC/FAIL/PART_SUC/TIMEOUT` 之后不再轮询。当前批量收敛要求同一 trace 下没有任何 pending、FAIL、PART_SUC 或 TIMEOUT 子任务才置 `async_status='success'`；存在错误且没有 pending 才置 `error`。当前结果索引同时读取 list 和 plan，并在部分场景要求同 trace 存在成功 plan。

本次仅把收敛和索引门控改为 list 口径。存在 list 子任务时，只由 list 的 pending/失败状态决定批任务收敛；没有 list 子任务时，沿用 Monitor 原有无子任务可收敛的行为，不额外等待或要求补造 list。plan 仍由同一个 pending 同步循环补状态，仍保留 30 分钟 `TIMEOUT` 兜底，但 plan 的终态不再阻塞批任务收敛，也不再触发批任务重试。plan 状态由 Monitor 同步回填报告池，成功后写入对应结果索引。

| 改动点 | 现状 | 改为 |
| --- | --- | --- |
| [`_get_completed_execution_candidates`](../../../monitor/src/monitor/app/services/subtask/query_service.py#L780) | 该 trace 无任何非终态子任务 | 仅 `task_type='list'` 无终态 |
| [`batch_update_execution_async_status`](../../../monitor/src/monitor/app/services/subtask/query_service.py#L1525) 的 success 条件 | 无 pending 子任务 | 无 pending list |
| 同上 error 条件 | 存在任意 FAIL/PART_SUC/TIMEOUT 且无 pending | 仅统计 list |
| [`_get_success_subtasks_for_traces`](../../../monitor/src/monitor/app/services/subtask/query_service.py#L879) | list/plan 混合，list 需同 trace 成功 plan | 只取成功 list，取消 plan 门控 |
| `_process_pending_subtask` | 补 list/plan 状态 | 不变（继续补 plan，供报告池读取） |

- plan 状态不再影响 `async_status`/`settled_status`，也不触发批任务重试；
- 通知逻辑不变：`need_notification` 仍取 list 行，list 成功即通知。

## 10. 异常与恢复

| 场景 | 处理 |
| --- | --- |
| 多实例重复领取 | scope 租约 + 领取事务，只有租约持有者能领取 |
| 领取后进程崩溃 | 派发占位 5 分钟后恢复。尚未开始外部调用的记录按原 attempt 回队。已进入调用阶段的记录标记为受理结果未知并释放容量，操作人员核实后可人工重试 |
| 外部接口超时（1 分钟）/网络异常 | 明确未受理的失败进入自动重试。读取或发送超时等受理结果未知的情况标记为失败并排除自动重试 |
| subtask 始终不写行 | 保持 `running`，依赖运维告警；池不主动判失败（用户确认） |
| plan 索引暂不可见 | Monitor 保持 `index_synced=0`，后续同步轮次补偿 |
| 入队重复推送 | `request_id` 幂等；未传时按新批次处理（用户确认允许重跑） |

## 11. 测试与验收

| 场景 | 预期 |
| --- | --- |
| 入队展开 | 一条请求按 `custs` 展开，`custName` 非必填且继承到执行行，`job_level` 快照正确，`enqueue_time` 由服务端写入 |
| 重跑入队 | 同 trace 再次入队成功，执行行属于新 `enqueue_id`，互不覆盖 |
| 排序 | `job_level` 高者先于低者；同等级按原入队时间 |
| 自动重试 | 失败后新建行，5 分钟内不被调度，5 分钟后可调度；attempt 到 3 停止 |
| 手动重试 | 立即可调度；成员级与批次级范围正确 |
| 状态回填 | SUC/FAIL/PART_SUC/TIMEOUT 映射正确；无行保持 running |
| 批任务收敛 | plan 未完成不阻塞批任务；plan 失败不影响批任务状态与重试 |
| 结果索引 | list 收敛时写入；Monitor 读取 plan SUC 后写入；重复处理幂等 |
| 并行度 | 有效 worker 按策略与反馈调整；占位 scope 不出现在模型池列表 |
| 前端 | 报告状态四态、列表状态、详情/往期/重试、加载/空态/失败态、排队时间与开始时间口径、池视图在 Chromium 108 下可用 |

## 12. 实现顺序

1. 两张表 SQL 与 scheduler 入队 API（含展开、`job_level` 查询、`request_id` 幂等）；
2. 调度循环（排序、`not_before_at`、租约、并行度复用）与状态回填、自动重试；
3. monitor 批任务收敛口径调整、状态回填与 plan 索引补偿；
4. 看板列表状态/报告状态列、报告详情、成员级与批次级重试；
5. 个人报告池视图（容量、队列、策略）；
6. 单测与集成测试、文档。
