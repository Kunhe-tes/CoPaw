# 个人报告池部署

Scheduler 按渠道共享并发额度。同一渠道先派发等级高的任务，同等级按入队时间和任务记录 ID 升序领取。在同一数据库事务内按可用额度批量领取并预占容量，提交后并发调用外部报告生成接口。派发中和执行中的任务都占用额度，派发失败或 Monitor 回填终态后释放额度。

领取到任务后继续下一轮扫描。整轮未领取到任务时等待 1 秒再扫描。每 60 秒检查一次过期领取。领取扫描日志 `report_pool_dispatch_scan` 区分 `result=lease_unavailable|capacity_full|no_due|claimed`。`capacity_full` 表示有到期排队但剩余额度为 0，`no_due` 表示无到期排队，`claimed` 附带 `available/claimed` 数量。

自动重试只处理符合条件的 Prompt 类子任务失败，且受理结果未知的记录不参与自动重试。每个运行轮次最多自动重试 2 次（轮次内 `retry_kind IN ('auto','rerun')` 的行最多 3 行，含首行）；轮次起点取「谱系内最后一个 `rerun` 行 ID」与「最新 enqueue 的首行 ID」的较大值。手动重试不占自动重试额度，重跑（`rerun`）或外部再次入队开启新一轮。所有重试/重跑行的 `attempt` 取谱系最大 `attempt + 1`；自动/手动重试沿用最新行的 `enqueue_id` 与身份字段，重跑行沿用最新行的 `enqueue_id`、`enqueue_time`、`job_level`、`factory_trace_id`、`bbk`、`cust_name` 等字段。

Monitor 结算符合条件的失败时，在同一事务追加 `queued` 记录并把 `not_before_at` 设为失败后 5 分钟。Monitor 的数据库账号需要对 `swe_cron_report_pool_tasks` 有 `INSERT` 权限。Scheduler 到期后通过常规领取派发。升级前已结算的失败记录不补建自动重试任务。

同一谱系存在排队或执行中的尝试时，禁止手动重试，包含等待到期的自动重试。其他符合条件的失败可手动重试，派发结果未知时需先核实原任务状态，再单条确认重试（`confirmedReportTaskId`）。批量重试目标按完整谱系身份去重。

## 看板管理操作

以下接口位于 `/api/scheduler/cron/report-pool`，均要求 manager 身份（`caller_identity`），且 `caller.source_id` 必须等于请求体 `sourceId`（不一致返回 403 `report_pool_source_forbidden`）。所有写操作在短事务内锁定最新执行行并校验最新状态，部分失败按行计入 `skipped`/`reasons`，单条操作或候选查询遇到存储异常时返回 503 `report_pool_storage_unavailable`。批量操作作用域只由维度与入队时间范围决定，不随列表筛选与分页缩小；时间参数带时区时统一转换为北京时间（UTC+8）naive 后比较，起止倒置返回 400 `invalid_cron_time_range`。

| 接口 | 请求作用域 | 响应 | 行为摘要 |
| --- | --- | --- | --- |
| `POST /rerun` | `sourceId/sapId/traceId/jobId/custUid/skillId` | `{queued, skipped, reasons}` | 最新行 `success` 且无在途行时追加 `rerun` 行；不存在 `report_not_found`、在途 `attempt_in_progress`、非完成 `latest_not_completed` |
| `POST /rerun-batch` | `member`：`sapId+traceId+jobId`；`skill`：`skillId+startTime+endTime`；`job`：`mainJobId+startTime+endTime` | `{queued, skipped, reasons}` | 作用域内每谱系最新报告中 `success` 的追加 `rerun` 行，其余计 `latest_not_completed` |
| `POST /tasks/skip` | `sourceId/reportTaskId` | `{skipped, reasons}` | 仅当执行行仍为 `queued` 且属于当前渠道时置 `skipped` 并写 `finished_at/updated_at`；否则 `not_found`/`not_queued` |
| `POST /cancel-unfinished` | 同 `rerun-batch` 的三种 scope，或 `source`（`sourceId`、`scope="source"`、`startTime`、`endTime`） | `{cancelled, skipped, reasons}` | 仅 `queued` 置 `skipped`；`dispatching/running` 不撤销，保留原状态并计入 `skipped`、原因 `in_flight_not_cancellable` |
| `POST /retry-failed-batch` | 同 `rerun-batch` 的三种 scope，或 `source`（`sourceId`、`scope="source"`、`startTime`、`endTime`） | `{queued, skipped, reasons}` | 枚举最新失败谱系逐个执行成员级重试规则；受理结果未知计 `dispatch_outcome_confirmation_required`（不自动重放）、在途 `attempt_in_progress`、锁内已非失败 `latest_not_failed` |
| `POST /pause` | `sourceId`、`paused`，可选 `skillId` | `{source_id, all_paused, skill_paused, paused}` | 不传 `skillId` 时暂停/恢复当前渠道全部技能（`skill_id='*'`）；传 `skillId` 时暂停/恢复该技能。暂停期间不领取该技能或渠道的排队任务，已在执行中的报告继续完成；恢复后排队任务继续派发 |

技能/主任务范围先在范围内按 `enqueue_time` 过滤执行行，再按谱系取最新行。主任务归属解析与 Monitor 同口径：优先使用已确认批次关系（报告行 → `swe_cron_execution_runs` 完整身份 → `swe_cron_managed_batch_members` → `swe_cron_managed_trigger_receipts`，取回执 `job_id`），其次 `swe_cron_jobs_v2` 在 `(job_id, tenant_id, source_id)` 唯一且由 Scheduler 管理、未删除时取非空 `parent_job_id`，归属缺失或历史任务回退为报告行自身 `job_id`。

详情页发起单条重试或重跑时传入 `expectedReportTaskId`。锁定的最新尝试若与该 ID 不同，返回跳过原因 `report_attempt_changed`，前端刷新后可重新选择。旧调用方仍可省略该字段，派发结果未知的报告仍须传入 `confirmedReportTaskId`。

新版批量操作如果在处理某条报告时遇到存储异常，会停止处理并返回已确认生效的数量。故障行和后续未处理行计入 `skipped`，原因是 `storage_error`，需要刷新核对。候选查询本身失败时仍返回 503。

## 待部署环境验证项（issue 04）

本地单测已覆盖领取扫描的 `lease_unavailable`/`capacity_full`/`no_due`/`claimed` 分支、批量领取与既有等待策略；以下压测项需在部署环境使用持续有到期排队任务的短任务样本验证并回填 issue 04 评论：

- 外部任务完成到报告池终态回填、终态回填到下一条领取的延迟（分钟级/秒级分布），以及占用变化。
- 积压期间每分钟完成数与补位延迟、吞吐是否改善，批量预占后的补位间隔。
- 1 秒等待下数据库查询频率与负载是否可接受，并确认仍保留渠道并发上限与任务等级优先级顺序。

部署前在 Scheduler 与 Monitor 共用的 MySQL 业务库执行 [技能暂停控制表增量 SQL](cron_personal_report_pool_skill_pause_upgrade.sql)。暂停和领取共用渠道报告池租约行锁，领取在锁内读取暂停名单。整渠道暂停时跳过领取，按技能暂停时通过参数化 `NOT IN` 过滤。

领取和满额探测显式指定 `idx_report_pool_source_queue`。用 `SHOW INDEX FROM swe_cron_report_pool_tasks` 核对定义，原五列索引执行[渠道队列索引升级 SQL](cron_report_pool_source_queue_manual_upgrade.sql)，缺少该索引时执行下方语句，已有六列索引时跳过。

```sql
ALTER TABLE swe_cron_report_pool_tasks
ADD INDEX idx_report_pool_source_queue (source_id, status, job_level DESC, enqueue_time, id, skill_id);
```

按渠道查询未使用的反馈样本时，已有库可执行 [渠道反馈索引升级 SQL](cron_report_pool_feedback_source_manual_upgrade.sql) 补齐 `idx_report_pool_feedback_source`。

报告管理按渠道、技能和入队时间筛选时，存量库可执行[技能查询索引升级 SQL](cron_report_pool_source_skill_time_manual_upgrade.sql) 补齐 `idx_report_pool_source_skill_time`。新库由完整建表脚本创建。

报告执行结算和终态补偿扫描使用 `idx_report_pool_running_task`。已有库通过 [运行任务索引升级 SQL](cron_report_pool_running_task_manual_upgrade.sql) 补齐，新库由首次建表 SQL 创建。

上线前在 Scheduler 与 Monitor 共用的 MySQL 业务库中执行 [个人报告池首次建表 SQL](cron_personal_report_pool_create.sql)。执行前确认已有批调度策略表 `swe_cron_dispatch_model_worker_policy`。

已有报告池通过 [容量反馈索引升级 SQL](cron_report_pool_feedback_scope_manual_upgrade.sql) 补齐 `idx_report_pool_feedback_scope`，新库由首次建表 SQL 创建。

| 环境 | `SCHEDULER_REPORT_POOL_EXTERNAL_BASE_URL` |
| --- | --- |
| ST | `http://agentframework.paasst.cmbchina.cn` |
| PRD | `http://agentframework.paas.cmbchina.cn` |

脚本创建入队表和执行表，并登记 `RMASSIST / report_pool / default` 的空策略配置，重复执行保留已有配置。首次入队前，在 RMASSIST 渠道进入「批调度看板（新）→ 个人报告池 → 个人报告池配置」，选择默认策略、按需设置时段并保存。默认策略留空期间，调度器会使用运行时兜底策略。

Scheduler 只有在 `SCHEDULER_REPORT_POOL_EXTERNAL_BASE_URL` 非空且数据库连接成功时才启动报告池调度循环。注册请求需提供 `factory_trace_id`，Scheduler 会将其复制到每条个人报告任务记录，并在调用外部报告生成接口时通过 `x-b3-traceid` Header 传递，同时发送 `Content-Type: application/json`。
