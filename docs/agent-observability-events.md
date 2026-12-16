# Agent 可观测日志与采集写入契约

SWE 将经过白名单过滤的 Agent 可观测记录写入 stdout。外部日志采集侧解析记录并直接写入 `SWE_DB_NAME` 指定应用库中的四张表。采集侧不需要等待 SWE 内部处理任务。

最终 DDL 位于 [agent_observability_schema.sql](../scripts/sql/agent_observability_schema.sql)。SWE 使用已有 `SWE_DB_*` 配置连接该数据库。四张目标表为 `swe_agentobs_runs`、`swe_agentobs_attempts`、`swe_agentobs_spans` 和 `swe_agentobs_events`。

## stdout 格式

每条记录是一行 `AGENTOBS <JSON>\n`。采集器匹配行首前缀，移除一次前缀和行结束符，然后解析 UTF-8 JSON。当前契约版本为 `schema_version: 2`。采集器应拒绝未知版本、未知 `record_type`、字段类型错误和目标必需字段缺失的记录。

`record_type` 决定唯一目标表和写入语义。

| `record_type` | 来源事件 | 目标表 | 唯一身份 | 写入语义 |
| --- | --- | --- | --- | --- |
| `run_snapshot` | `run.accepted`、`run.state`、`run.ended` | Runs | `obs_run_id` → `run_id` | 完整行 UPSERT |
| `attempt_snapshot` | `attempt.started`、`attempt.ended` | Attempts | `obs_attempt_id` → `attempt_id` | 完整行 UPSERT |
| `span_snapshot` | `span.started`、`span.ended` | Spans | `obs_span_id` → `span_id` | 完整行 UPSERT |
| `fact_event` | `span.event`、审批、资产及其他独立事实 | Events | `event_id` | 幂等插入 |

快照使用稳定实体 ID。每次状态变化都会输出该实体当前完整快照。对于目标列中的可空字段，记录显式输出 `null` 或依字段映射定义写入 SQL `NULL`。快照覆盖更新必须为目标行中的所有列赋值，不得把一条状态事件当作部分字段 patch。`event_id` 标识一次日志事实，重放同一行日志时保持不变。

## 通用字段

业务记录包含 `schema_version`、`record_type`、`event_id`、`event_name`、`occurred_at`、`producer_id`、`entity_kind`、`entity_id`、`phase_key`、`local_seq`、`obs_run_id`、`run_started_at`、`capture_enabled`、`content_capture_enabled` 和 `scope`。`scope` 提供 `service_unit_id`、`source_id`、`tenant_id` 和 `agent_id`。`observer.health` 是不关联 Run 的独立事实。

SWE 输出的 `occurred_at`、`run_started_at`、`attempt_started_at`、`started_at` 和 `ended_at` 统一使用北京时间，格式为 `YYYY-MM-DD HH:mm:ss.SSSSSS`。采集器可以直接绑定到 `DATETIME(6)`，可空值写 SQL `NULL`。`scope` 中的身份值按 UTF-8 编码写入 DDL 的 `VARBINARY` 列，避免数据库排序规则改变身份匹配。

`metadata_text` 保存该记录经过 emitter 白名单处理后的 JSON 对象。它用于保留表列之外的有限元数据。正文、提示词、工具参数/结果、异常栈和密钥不会进入元数据日志。

## 快照列映射

Runs 从 `scope` 映射服务、Source、tenant 和 Agent 身份。`business_ref.chat_id`、`business_ref.root_question_msgid` 和 `business_ref.session_id` 分别映射为 `chat_key`、`root_question_key` 和 `session_key`。`business_ref.predecessor_run_id` 映射为 `predecessor_run_id`，缺省时写 SQL `NULL`。`obs_run_id` 写入 `run_id`。`started_at` 优先取顶层 `started_at`，缺省时取 `run_started_at`。`ended_at`、`status`、`quality`、`duration_us`、`terminal_fact_source`、`capture_enabled` 和 `content_capture_enabled` 写入同名列。`run_started_at`、`business_ref` 与其余允许的 Run 元数据保留在 `metadata_text`。

Attempts 将 `obs_attempt_id` 和 `obs_run_id` 映射为 `attempt_id` 和 `run_id`。`started_at` 优先取顶层 `started_at`，缺省时取 `attempt_started_at`。`attempt_index`、`predecessor_attempt_id`、`ended_at`、`status`、`duration_us` 和 `content_capture_enabled` 写入同名列。批准后的续跑从经过身份校验的审批恢复上下文读取 `approval_request_id`，映射为 `approval_request_key`。`attempt_started_at` 与其他安全元数据保留在 `metadata_text`。

Spans 使用 `obs_span_id`、`obs_run_id`、`obs_attempt_id`、`parent_obs_span_id`、`span_type`、`operation`、`kind`、`name`、`step_index`、开始/结束时间、状态、错误分类、耗时、Token 与模型/工具身份字段写入对应列。`model_io_input_state`、`model_io_output_state` 及相应 `model_io_*_es_doc_id` 分别映射为 `model_input_state`、`model_output_state` 和对应文档标识列；工具正文状态和标识写入 `tool_input_*`、`tool_output_*` 列。剩余白名单元数据（包括 `metrics`、`capture_quality`、Provider 诊断摘要、Hook 信息与 Jev 判定摘要）写入 `metadata_text`。Jev 判定使用 `Guard` Span，`operation` 为 `jev.user_input` 或 `jev.shell`，`name` 为 `jev`；允许的元数据字段包括 `jev_stage`、`jev_action`、`jev_reason_codes`（逗号分隔风险项）、`jev_invalid_risks`、`jev_scores`（`risk:score` 逗号分隔）以及布尔值 `jev_failed`、`jev_skipped`。

## 事实事件

`fact_event` 保持单条事实，不合并到 Run、Attempt 或 Span 快照。每条记录必须有稳定 `event_id`、`event_name`、`occurred_at` 和关联实体字段。审批请求与审批决定各自是一条事件，使用相同 `approval_request_id` 关联，并分别保留各自的发生时间。正文受 `SWE_AGENTOBS_CONTENT_ENABLED` 控制，并按事实类型使用独立 ES 文档。`content_state` 描述采集或入队状态，`es_doc_id` 由 `doc_kind`、`approval_request_id` 和事实类型确定。模型和工具文档标识分别由 `doc_kind` 与 Run/Span/方向确定。入队状态不表示 ES 已持久化，读取时必须向 ES 确认文档和身份。

采集端使用 `INSERT IGNORE` 或等价的按主键幂等插入。仅 `event_id` 是事实去重键。生命周期槽位、到达顺序或不同 `event_id` 不得被用于推断或覆盖快照状态。

## 采集顺序与失败处理

同一租户的日志由同一 Pod 按产生顺序串行写入。Run、Attempt、Span 通过其稳定 ID 执行包含全部目标列的 `INSERT ... ON DUPLICATE KEY UPDATE`。更新子句为每个目标列赋新快照值，包括可空列。Events 按 `event_id` 幂等插入。采集器不维护实体版本、不合并多条日志、不依赖跨 Pod 同租户并发写入。

MySQL 事务提交结果未知时，采集器可以重放原记录。快照重放覆盖同一实体行，事实重放由 `event_id` 去重。数据库写入失败时，采集端负责按原记录重试。SWE 不创建 inbox、投影器、状态恢复或重建任务。采集端写入失败不改变 Agent 业务执行结果。

采集权限仅授予四张目标表所需的直接写入权限。部署流程、ES 映射和端到端验收见 [生产部署说明](deployment/agent-observability-production.md)。
