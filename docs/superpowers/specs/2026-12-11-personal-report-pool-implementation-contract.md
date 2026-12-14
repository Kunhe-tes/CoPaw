---
title: 个人报告池实施契约
status: active
date: 2026-12-11
origin: docs/superpowers/specs/2026-12-11-personal-report-pool-design.md
---

# 个人报告池实施契约

本文把个人报告池设计转化为开发、联调和验收可以直接使用的契约。本文约束 Scheduler、Monitor、外部客户经营方案服务和 Console 之间的字段、状态与事务边界。

## 1. 领域身份与边界

报告池入口是外部调用接口，不要求 `X-Tenant-Id`、`X-Source-Id`、`X-User-Id` 请求头。请求体中的 `sapId` 是财富域用户身份，也是基础设施层使用的 `tenant_id`。Scheduler、Monitor 和 Console 的所有报告池查询都必须带 `sapId` 与 `sourceId`，不能只凭 `traceId` 或 `jobId` 查询。

报告池不接管普通 Cron 和模型池任务。Scheduler 只负责客户级个人报告的排队、容量控制和外部派发。Monitor 负责通过现有子任务状态同步链路完成报告状态回填和 plan 结果索引。

## 2. Scheduler 外部接口

### 2.1 入队

`POST /api/scheduler/cron/report-pool/enqueues`

请求体：

```json
{
  "requestId": "req-001",
  "sourceId": "RMASSIST",
  "traceId": "trace-001",
  "jobId": "job-001",
  "skillId": "skill-001",
  "sapId": "SAP001",
  "bbk": "110",
  "custs": [
    {"custUid": "C001", "custName": "张*"},
    {"custUid": "C002"}
  ]
}
```

字段规则：

| 字段 | 规则 |
| --- | --- |
| `requestId` | 可选。非空时在同一入队表中幂等，重复请求返回原 `enqueueId` 和原统计 |
| `sourceId` | 必填，最大 64 字符 |
| `traceId` | 必填，最大 64 字符 |
| `jobId` | 必填，最大 64 字符 |
| `skillId` | 必填，最大 64 字符 |
| `sapId` | 必填，直接映射为基础设施层 `tenant_id` |
| `bbk` | 必填，保存为报告任务的机构上下文 |
| `custs` | 非空数组，最多 1000 项 |
| `custUid` | 必填，单次请求内去重 |
| `custName` | 可选，只保存调用方提供的脱敏值 |

成功响应：

```json
{
  "enqueueId": 12,
  "accepted": 2,
  "duplicated": 0,
  "skipped": 1
}
```

服务端事务：

1. 校验请求字段和客户列表。
2. `requestId` 非空时锁定同值入队行，已存在则返回原结果。
3. 查询 `jobId + sapId + sourceId` 对应的 `batch_follow_level`，查不到按 0 入队并写告警。
4. 写入一条入队行。
5. 对去重后的客户写入 `attempt=1`、`retryKind='auto'`、`status='queued'` 的执行行。
6. 入队行和执行行在同一事务提交，未提交不得返回成功。

### 2.2 成员级人工重试

`POST /api/scheduler/cron/report-pool/retry`

```json
{
  "sourceId": "RMASSIST",
  "sapId": "SAP001",
  "traceId": "trace-001",
  "jobId": "job-001",
  "custUid": "C001",
  "skillId": "skill-001"
}
```

接口只创建队列行，不调用外部服务。事务内按 `sapId + sourceId + traceId + jobId + custUid + skillId` 锁定最新行：

- 最新行不是 `failed`，返回 `skipped`，原因 `latest_not_failed`。
- 存在其他 `queued/dispatching/running` 行，返回 `skipped`，原因 `attempt_in_progress`。
- 最新行是 `failed` 且无在途行，创建 `attempt = max(attempt)+1`、`retryKind='manual'`、`status='queued'` 的新行。

手动重试没有次数上限。每次手动重试仍必须经过报告池容量、租约和排序流程。

外部受理结果未知时，操作人员核实原任务已停止或未受理后，可通过单条重试提交该次执行的 `confirmedReportTaskId`。Scheduler 在事务内匹配最新失败行。未确认及批量操作返回 `dispatch_outcome_confirmation_required`。

### 2.3 批次级人工重试

`POST /api/scheduler/cron/report-pool/retry-batch`

```json
{
  "sourceId": "RMASSIST",
  "sapId": "SAP001",
  "batchId": "batch-001"
}
```

Scheduler 校验 `batchId + sourceId + sapId` 后，从批次成员的初始/当前执行解析报告任务，按 `(sapId, sourceId, traceId, jobId, custUid, skillId)` 逐项执行成员级规则，单次事务提交所有新队列行。单 job 重试仍兼容 `traceId + jobId` 请求。响应返回：

```json
{
  "queued": 3,
  "skipped": 2,
  "reasons": {
    "latest_not_failed": 1,
    "attempt_in_progress": 1
  }
}
```

## 3. 数据表契约

### 3.1 入队表

表名 `swe_cron_report_pool_enqueues`。

核心字段：`id`、`request_id`、`source_id`、`trace_id`、`job_id`、`skill_id`、`sap_id`、`bbk`、`job_level`、`custs`、`enqueue_time`、`created_at`。

约束：

- `request_id` 非空时按 `(sap_id, source_id, request_id)` 建立唯一索引。由于 MySQL 允许多个 NULL，空 requestId 允许重复入队。
- `sap_id` 是租户查询边界，所有详情和重试 SQL 必须带 `sap_id`、`source_id`。
- `custs` 保存入队快照，执行表保存单客户字段，报告运行不再回读 JSON 客户列表。

### 3.2 执行表

表名 `swe_cron_report_pool_tasks`。

核心字段：

```text
id, enqueue_id, source_id, trace_id, job_id, skill_id,
sap_id, bbk, custuid, cust_name, job_level, enqueue_time,
status, retry_kind, attempt, task_id, template_id,
template_result_id, result_id, index_synced,
not_before_at, started_at, finished_at,
error_type, error_reason, created_at, updated_at
```

状态只允许：

```text
queued -> dispatching -> running -> success
                              \-> failed
```

`dispatching` 表示已领取但尚未完成外部调用。`running` 表示已获得外部 `taskId`。`success` 和 `failed` 是终态。

索引：

- `(sap_id, source_id, status, job_level, enqueue_time)`：候选领取。
- `(sap_id, source_id, trace_id, job_id, custuid, skill_id, id)`：最新尝试聚合。
- `(sap_id, index_synced, status)`：索引补偿。
- `(enqueue_id, custuid, attempt)`：尝试唯一性。

## 4. 外部客户经营方案接口

Scheduler 调用：

- ST：`http://agentframework.paasst.cmbchina.cn`
- PRD：`http://agentframework.paas.cmbchina.cn`
- 路径：`/cust-business/cust/generate-html/retry-by-cust-skill`
- 方法：`POST`
- Header：只发送 `Content-Type: application/json`

请求体：

```json
{
  "custUid": "C001",
  "skillId": "skill-001",
  "sapId": "SAP001",
  "traceId": "trace-001",
  "forceRerun": true
}
```

响应成功条件同时满足：

1. HTTP 状态为 2xx。
2. JSON 顶层存在 `code`、`msg`、`data`。
3. 业务 `code` 等于数字 `200` 或字符串 `"200"`。
4. `data.taskId` 非空，且 `data.custResultList` 中存在 `custUid` 与当前客户相同的结果项。

成功时保存 `data.taskId`、`templateId`、`templateResultId`、当前客户 `resultId`，执行行置 `running`。其他业务码、非 2xx、JSON 格式错误、缺少 `data.taskId` 或缺少当前客户结果项都置 `failed`，并保存稳定的 `error_type`。

## 5. 调度和事务边界

调度循环按 `sapId + sourceId` 分池。每次领取在短事务内完成：

1. 获取 scope lease。
2. 读取最新 capacity 快照。
3. 统计该 scope 的 queued/dispatching/running 占用。
4. 按 `job_level DESC, enqueue_time ASC, id ASC` 锁定候选。
5. 将候选置为 `dispatching` 并写 `started_at`。
6. 提交事务。

外部 HTTP 调用在领取事务提交后执行。发出请求前记录开始调用的标记，回写时校验任务 ID、领取令牌和 `dispatching` 状态。派发占位 5 分钟后可恢复。尚未开始调用的任务按原尝试回队。已开始调用但受理结果未知的任务标为失败并释放槽位，人工核实后可重试。

## 6. Monitor 状态同步和索引

Monitor 继续只轮询空状态 plan/list 子任务。超过 30 分钟的空状态子任务标记 `TIMEOUT`。

Monitor 在同一轮完成外部状态查询后，先更新 `swe_cron_subtasks`，再按 `trace_id + task_id` 更新报告池运行行：`SUC` 映射为 `success`，`FAIL/PART_SUC/TIMEOUT` 映射为 `failed`。Scheduler 不再读取子任务状态，也不运行独立的报告结算循环。

批任务收敛改为：

- 存在 list 子任务时，只判断 list 的 pending、FAIL、PART_SUC、TIMEOUT。
- 不存在 list 子任务时，不额外要求补造 list，沿用无子任务的既有收敛行为。
- plan 不阻塞 `async_status`、`settled_status` 和批任务重试。

Monitor 用报告池执行行主键唯一关联执行上下文。`sapId` 写入结果索引的 `tenant_id`。只有 plan 行为 `SUC` 且 `template_id/result_id` 有效时才写索引。结果索引写入使用现有幂等逻辑。

报告池任务变为 `success` 后，如果 plan 行暂时不可见，保留 `index_synced=0`。Monitor 后续同步轮次扫描 `success AND index_synced=0` 并补写索引，成功后更新为 1。

## 7. 容量反馈

报告池使用 scope `(sourceId, report_pool, default)`，不参与模型池 scope 列表。

反馈统计：

| 报告池状态 | feedback 字段 |
| --- | --- |
| queued | `pending_count` |
| dispatching | `claimed_count` |
| running | `running_count` |
| success | `success_count` |
| failed | `failure_count` |

只有已经观察到外部终态的行进入错误率。`index_synced=0` 不影响执行成功/失败统计。报告池反馈通过现有 `ManagedCapacityFeedback` 的 `scopes/tick/summarize` 接口提供；`unused_only=true` 时返回尚未消费的报告任务主键，容量快照写入事务同时把这些行的 `worker_feedback_used` 置 1，避免同一终态重复计入。模型池读取和容量界面排除 `provider_id='report_pool'`，个人报告池使用独立查询与策略面板。

## 8. Monitor 看板查询接口

批次成员详情通过 `POST /api/monitor/report-pool/member-statuses` 批量读取当前页报告状态，最多 100 个成员身份，避免逐行请求。请求使用可信 Console 身份 Header，Body 只含成员的 `sapId/traceId/jobId`。响应按 `sapId + traceId + jobId` 返回 `no_report/running/failed/success` 四态。

报告详情 GET 使用可信管理看板 Header 解析来源，并在 query 中带 `sapId`、`traceId`、`jobId`。Scheduler 对外提供的入队/重试接口不要求身份 Header，身份从请求体读取；Monitor 管理看板读取接口沿用现有 manager/admin 身份检查。

个人报告池 worker 视图使用 `GET /api/monitor/cron/managed-dispatch/report-pool/workers?page=1&page_size=20&skillId=...`。该接口沿用管理看板的 manager/admin 权限校验，返回当前来源的排队/派发/运行占用、最新容量、容量调整历史、技能筛选项和 report_pool/default 策略。模型池视图过滤这个专用 scope。

## 9. 失败和重试

- 自动失败且 `attempt < 3`：创建下一条 `retryKind='auto'`，`not_before_at=now+5m`。
- 自动第 3 次失败：保持 failed，不再自动追加。
- 受理结果未知的记录不进入自动重试或容量反馈。自动重试分页前排除已用完 3 次自动尝试的记录。
- 人工重试：不受次数上限，创建 `retryKind='manual'`、`status='queued'`、`not_before_at=now`。
- 外部返回业务失败、非 2xx、响应缺少 taskId：统一进入 failed。
- plan 行长时间不出现：报告任务保持 running，由运维告警处理，报告池不自行猜测失败。

## 10. 验收矩阵

| 类别 | 必须通过 |
| --- | --- |
| 入队 | 幂等、展开、客户去重、job_level 快照、事务可见性 |
| 外部调用 | HTTP 2xx、业务 code 200、taskId 匹配、错误分类、forceRerun=true |
| 调度 | 租约互斥、容量限制、优先级、事务外 HTTP |
| 重试 | 自动 3 次、手动无限次、在途跳过、统一排队 |
| Monitor | list 收敛、plan 不阻塞、30 分钟 TIMEOUT、plan-index 幂等 |
| 隔离 | 所有读写带 sapId/sourceId，不能跨身份读取或重试 |
| 容量 | 报告池独立 scope，容量调节读取成功/失败反馈且不污染模型池 |
| Console | 批次成员四态、详情、历史、重试反馈、个人报告池占用/容量/策略、加载/空态/失败态 |
