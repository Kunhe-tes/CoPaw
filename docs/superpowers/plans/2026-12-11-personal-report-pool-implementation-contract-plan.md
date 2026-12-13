---
title: 个人报告池实施契约计划
type: feat
status: active
date: 2026-12-11
origin: docs/superpowers/specs/2026-12-11-personal-report-pool-design.md
---

# 个人报告池实施契约计划

## 1. 目标与边界

把个人报告池设计稿落成可实现、可联调、可验收的跨服务契约。首轮交付聚焦接口、状态、数据和权限边界，保持外部报告接口统一使用 `forceRerun=true`。报告执行仍由外部系统完成，Scheduler 只负责持久化入队、容量控制和派发，Monitor 负责状态同步、报告池状态回填与结果索引，Console 负责展示和重试入口。

本计划不改变现有普通 Cron、模型池调度或非报告任务的运行语义。超时结果未知与重复派发治理沿用现有调度边界，作为独立风险项记录，暂不在本轮扩展。

## 2. 已确认的实施契约

- 外部接口基址通过 Scheduler 配置注入：ST `http://agentframework.paasst.cmbchina.cn`，生产 `http://agentframework.paas.cmbchina.cn`。
- 外部路径为 `/cust-business/cust/generate-html/retry-by-cust-skill`，请求使用 `POST application/json`。
- 请求字段映射为 `custUid`、`skillId`、`sapId`、`traceId`、`forceRerun=true`。
- 外部成功必须返回统一响应 `code=200`，并在当前客户的 `custResultList` 中提供 `taskId`。缺少 `taskId` 视为协议失败；HTTP 状态码和业务码分别校验。
- 手动重试创建 `queued` 执行行，进入统一报告池调度；自动尝试最多 3 次，手动重试可继续追加，没有固定次数上限。
- `report_task_id` 唯一定位报告池执行行；`trace_id`、`task_id`、`sap_id`、`source_id` 做一致性校验。报告池外部入口不要求身份 Header，`source_id`、`sap_id` 等上下文从请求体读取，`sap_id` 直接作为基础设施层 `tenant_id` 参与查询边界。
- 当前 Monitor 继续轮询 plan，批任务收敛只看 list，Monitor 在同一同步链路中回填报告池并写 plan 索引。
- 报告池使用独立容量 scope `(source_id, report_pool, default)`，反馈不混入模型池。

## 3. 实现单元

### U1：数据库与配置契约

**目标**：新增入队表、执行表、必要索引和外部接口配置，支持增量初始化和已存在数据库升级。

**文件**：

- `scheduler/src/scheduler/app/database/schema.py`
- `scheduler/src/scheduler/migrate_report_pool.py`
- `scheduler/src/scheduler/config/constant.py`
- `scheduler/src/scheduler/config/envs/dev.json`
- `scheduler/src/scheduler/config/envs/prd.json`
- `docs/deployment/cron_personal_report_pool.md`
- `tests/unit/scheduler/test_report_pool_schema.py`

**关键决策**：执行表保留 `retry_kind`，自动行最多 `attempt=3`，人工行继续递增 attempt；不再使用单次人工重试唯一槽位。

**测试场景**：首次建表、重复建表、升级已有表、索引覆盖入队排序/状态扫描/索引补偿、ST/PRD 配置读取和空配置拒绝。

### U2：Scheduler 入队、重试和外部客户端契约

**目标**：提供入队、成员级重试、批次级重试，所有写操作事务化，重试只写队列行；实现统一外部接口客户端和响应分类。

**文件**：

- `scheduler/src/scheduler/app/routers/report_pool.py`
- `scheduler/src/scheduler/app/models/report_pool.py`
- `scheduler/src/scheduler/app/services/cron/report_pool/retry.py`
- `scheduler/src/scheduler/app/services/cron/report_pool/external_client.py`
- `scheduler/src/scheduler/app/routers/__init__.py`
- `tests/unit/scheduler/test_report_pool_api.py`
- `tests/unit/scheduler/test_report_pool_external_client.py`

**测试场景**：请求幂等、客户展开、重复客户跳过、job_level 快照、Body 身份字段格式校验、自动重试上限、连续手动重试、在途重复点击跳过、统一响应成功/业务失败/系统失败/缺少 taskId。

### U3：Scheduler 调度、结算和容量反馈

**目标**：复用现有租约和容量调整器，新增报告池 scope 的领取、外部调用和反馈汇总。报告状态结算由 Monitor 完成。

**文件**：

- `scheduler/src/scheduler/app/services/cron/report_pool/dispatcher.py`
- `scheduler/src/scheduler/app/services/cron/managed/feedback.py`
- `scheduler/src/scheduler/app/services/cron/managed/capacity.py`
- `scheduler/src/scheduler/app/services/cron/capacity_claim.py`
- `scheduler/src/scheduler/app/services/cron/scheduling_service.py`
- `scheduler/src/scheduler/app/services/cron/report_pool/worker.py`
- `tests/unit/scheduler/test_report_pool_dispatcher.py`
- `tests/unit/scheduler/test_report_pool_feedback.py`
- `tests/unit/scheduler/test_report_pool_capacity_gate.py`

**测试场景**：优先级排序、租约竞争、容量占满、外部成功回填 taskId、报告池反馈不污染模型池反馈、manual/auto 任务进入同一队列。

### U4：Monitor 收敛、状态回填和报告查询

**目标**：让批任务收敛只看 list，保留 plan 状态同步，在同一 Monitor 同步链路回填报告池并写 plan 索引，提供报告状态和 `report_url` 查询。

**文件**：

- `monitor/src/monitor/app/services/subtask/query_service.py`
- `monitor/src/monitor/app/services/subtask/sync_service.py`
- `monitor/src/monitor/app/routers/report_pool_query.py`
- `monitor/src/monitor/app/services/cron/report_pool_query.py`
- `monitor/src/monitor/app/services/cron/report_pool_workers.py`
- `monitor/src/monitor/app/services/cron/managed_board.py`
- `tests/unit/monitor/test_report_pool_plan_index.py`
- `tests/unit/monitor/test_report_pool_status_sync.py`
- `tests/unit/monitor/test_report_pool_query.py`
- `tests/unit/monitor/test_report_pool_workers.py`

**测试场景**：plan 未完成不阻塞 list 收敛、plan 失败不触发批任务重试、无 list 时沿用无子任务收敛语义、Monitor 同步回填报告池状态、索引补偿、重复处理幂等、报告状态四态和历史尝试查询。

### U5：Console 看板和报告池视图

**目标**：增加列表状态/报告状态、详情、历史结果、可重复人工重试和报告池容量视图，覆盖加载/空态/失败态并保持 Chromium 108 兼容。

**文件**：

- `console/src/pages/...`（以现有 Managed Cron 看板实际组件为准）
- `console/src/pages/Monitor/ManagedBatchDispatch/BatchDetail.tsx`
- `console/src/pages/Monitor/ManagedBatchDispatch/ReportPoolDetails.tsx`
- `console/src/pages/Monitor/ManagedBatchDispatch/ReportPoolWorkers.tsx`
- `console/src/pages/Monitor/ManagedBatchDispatch/index.tsx`
- `console/src/pages/Monitor/ManagedBatchDispatch/WorkerPolicyPanel.tsx`
- `console/src/api/modules/managedBatchBoard.ts`
- `console/src/pages/Monitor/ManagedBatchDispatch/BatchDetail.test.tsx`
- `console/src/api/modules/managedBatchBoard.test.ts`
- `tests/unit/monitor/test_report_pool_workers.py`
- 对应测试文件

**测试场景**：批次成员四态聚合、重试按钮排队反馈、重复点击、无结果/无历史/筛选无匹配、查询失败状态、queued 显示入队时间、dispatching/running 显示开始时间、报告链接新标签页打开、个人池容量/历史/策略展示。

## 4. 实施顺序与依赖

1. U1 建表和配置契约。
2. U2 API、重试事务和外部客户端。
3. U3 调度、结算和容量反馈。
4. U4 Monitor 收敛、状态回填和索引。
5. U5 Console 展示和交互。
6. 集成验收、部署说明和设计稿状态更新。

U2 依赖 U1，U3 依赖 U1/U2，U4 依赖 U1/U2，U5 依赖 U2/U4。

## 5. 需要在实现前锁定的事项

- 外部接口按当前文档只发送 `Content-Type: application/json`，不追加未定义的鉴权 Header；若部署后网关要求凭据，另行增加配置化 Header 契约。
- Monitor 与 Scheduler 是否继续共用同一数据库连接配置和事务可见性。
- report_url 的域名、参数编码和客户信息脱敏规则。

这些事项不改变已确认的报告池状态机，但会影响接口模型和部署配置。
