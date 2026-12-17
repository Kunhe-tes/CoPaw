# Agent 可观测 Console 接口与交互交接

核对日期为 2026-12-07。本文依据当前工作区源码，基准提交为 `8a338b07f`。包含 Console 页面调用的 17 个接口，以及 2 个运维辅助接口。请求和响应示例使用虚构数据。

## 请求约定

- 下文路径包含实际 HTTP 前缀 `/api/agent-observability`。使用 Console 的 `request()` 时传入去掉 `/api` 的路径，封装会补齐 API 前缀。全部使用 GET，无请求体。
- Console 从登录及嵌入上下文生成请求头，包括 `X-Source-Id`、`X-User-Role`、`X-User-Id`、`X-Tenant-Id`，以及适用的 `X-Agent-Id` 和令牌。页面支持 Manager 和管理员角色，服务端以当前请求的 Source 限定观测查询。指定其他 Source 的过滤请求会被拒绝。附件读取另有文件和 Chat 归属检查。
- 路径中的 ID 应做 URL 编码。Run、Span、Event 等观测身份在相关后端入口按 UUID 校验。会话接口中的 `chat_id` 和 `session_id` 是两种业务身份，时间线以 `chat_id` 为路径参数。
- 时间窗参数使用带时区的 ISO 8601 字符串，例如 `2026-12-06T00:00:00+08:00`。响应中的时间通常也是带时区的字符串。`*_us` 为微秒，`*_ms` 为毫秒。
- 除媒体接口外，成功响应为 JSON。字段表中的 `?` 表示按条件出现，`| null` 表示可空。`object` 或 `unknown` 表示实现允许动态结构。数据库行中的标志可能以 `0/1` 表示。
- 分页通常使用 `cursor` 和响应中的 `next_cursor`。Run 详情使用 `span_cursor` 和 `spans_next_cursor`，会话正文证据使用条目级续读游标。沿用对应查询的原筛选和身份上下文，切换 Source 或筛选后从第一页开始。
- 常见 HTTP 错误包括 `400`（参数、时间窗或游标无效）、`403`（权限或 Source 校验失败）、`404`（记录不存在或不可见）、`422`（参数校验失败或查询范围过大）、`503`（存储或查询不可用）。约束触发时部分接口会返回 `413`。错误响应通常含 `detail`。正文接口还会用 HTTP 200 返回业务状态，见各接口说明。

实现入口见 [Console 请求封装](../console/src/api/request.ts)、[请求头](../console/src/api/authHeaders.ts)、[观测查询路由](../src/swe/observability/query.py) 和 [会话查询路由](../src/swe/observability/sessions.py)。

## 执行记录与链路

### 01 · GET /api/agent-observability/runs

**输入**

| 参数 | 类型与约束 |
| --- | --- |
| `start`、`end` | 可选时间窗 |
| `run_id`、`attempt_id` | 可选精确 ID，各最长 36 字符 |
| `session_id`、`agent_id` | 可选精确筛选，分别最长 1024、256 字符 |
| `source_id` | 可重复 query 参数，须在当前 Source 范围内 |
| `status` | `accepted`、`running`、`waiting_approval`、`succeeded`、`failed`、`cancelled`、`timed_out`、`rejected` |
| `min_duration_ms` | 整数，0 至 31,536,000,000 |
| `sort_by` | `started_at`（默认）或 `duration_us`，降序 |
| `limit`、`cursor` | 每页默认 50，范围 1–200。游标最长 2048 字符 |

**输出**为 `{ capture_enabled: boolean, items: Run[], next_cursor: string | null, generated_at: datetime, window_start: datetime, window_end: datetime }`。候选范围过大时可返回 `422 range_too_large`。精确 ID 查询可能包含统计窗口外的记录。

**当前交互**为执行记录表格。URL 的 `idType` 和 `id` 由前端转换为对应的精确查询参数。排序、时间、状态和耗时筛选由服务端执行。 [页面实现](../console/src/pages/AgentObservability/index.tsx)

### 02 · GET /api/agent-observability/runs/{run_id}

**输入**包含必填路径参数 `run_id`，以及可选的 `attempt_id`、`span_limit`（默认 200，范围 1–500）、`span_cursor`（最长 2048 字符）。

**输出**为 `{ capture_enabled: boolean, run: Run, attempts: Attempt[], spans: Span[], generated_at: datetime, spans_has_more: boolean, spans_next_cursor: string | null }`。Attempt 按序号升序。Span 按 `started_at`、`span_id` 升序。`attempt_id` 限制本次返回的 Span，响应仍包含 Run 的 Attempts。

**当前交互**为 Run 概览、Attempt 切换、执行树和瀑布图。切换 Attempt 和加载后续节点复用该接口。 [执行树](../console/src/pages/AgentObservability/AttemptView.tsx) · [刷新逻辑](../console/src/pages/AgentObservability/useRunRefresh.ts)

### Run 输入 Token 分布 · GET /api/agent-observability/runs/{run_id}/input-token-distribution

返回 `{ categories: Record<string, number> }`，统计当前 Run 全部 Attempt 中可用模型输入的分类 Token 数。键为 `system`、`developer`、`tool_description`、`user`、`assistant`、`tool_call`、`tool_result`、`other`；无可统计内容时返回空对象。优先使用每次请求的输入快照，逻辑调用没有可用请求快照时回退其输入快照；不返回输入正文。分类数字按 UTF-8 字节估算，与 Provider 返回的总量可能不同。

### 03 · GET /api/agent-observability/runs/{run_id}/spans/search

**输入**包含 `run_id`，以及 `attempt_id?`、`q?`（最长 128 字符）、`errors_only`（默认 false）、`limit`（默认 100，范围 1–200）、`cursor?`（最长 2048 字符）。至少提供非空关键词或 `errors_only=true`。

**输出**为 `{ items: Span[], next_cursor: string | null, generated_at: datetime }`。候选超过 50,000 时可返回 `422 range_too_large`。响应体超过 1,000,000 字节时返回 `413 span_search_too_large`。

**当前交互**为当前 Attempt 的关键词搜索和整条 Run 的异常节点筛选。点击搜索结果会定位目标节点。 [执行树](../console/src/pages/AgentObservability/AttemptView.tsx)

### 04 · GET /api/agent-observability/runs/{run_id}/spans/{span_id}/ancestors

**输入**包含 `run_id`、`span_id`，以及 `limit`（默认 64，范围 1–64）、`cursor?`。

**输出**为 `{ items: Span[], next_cursor: string | null, quality: string, generated_at: datetime }`。`items` 从目标节点或续读节点向父节点排列。`quality` 为 `complete`、`cycle`、`parent_missing` 或 `depth_limited`，达到深度上限时游标指向后续父节点。

**当前交互**用于打开 Span 深链接、定位搜索结果，以及补齐执行树缺少的父节点。 [执行树](../console/src/pages/AgentObservability/AttemptView.tsx)

### 05 · GET /api/agent-observability/runs/{run_id}/events

**输入**包含 `run_id`，以及 `span_id?`、`view=events|links`（默认 `events`）、`limit`（默认 100，范围 1–500）、`cursor?`（最长 2048 字符）。

**输出**为 `{ items: Event[], next_cursor: string | null, generated_at: datetime }`，按 `occurred_at`、`event_id` 倒序。原始事件扩展字段以 `metadata` 对象返回。`view=links` 只返回带有效去重关联的事件，条目可省略审批和直接关联列。

| Event 字段 | 含义 |
| --- | --- |
| `event_id`、`event_name`、`entity_kind`、`entity_id` | 事件及其所属实体 |
| `occurred_at`、`phase_key`、`local_seq` | 发生时间、阶段及局部顺序 |
| `run_id?`、`attempt_id`、`span_id?` | 关联身份，适用字段可空 |
| `approval_request_id?`、`content_state?`、`es_doc_id?` | 审批请求及内容元数据，可空 |
| `metadata` | 动态事件对象。UI 使用 `event_type?`、`links?` 等字段。关联条目含 `relation_type`，适用时含 `obs_run_id?`、`obs_attempt_id?`、`obs_span_id?` 或 `target_unavailable?` |

**当前交互**为「事件」和「关联」页签。审批请求与决策各自有时间和事件 ID。关联目标可用时可以跳转。 [事件与资产面板](../console/src/pages/AgentObservability/SpanRecords.tsx)

### 06 · GET /api/agent-observability/runs/{run_id}/assets

**输入**包含 `run_id`，以及 `span_id?`、`limit`（默认 32，范围 1–32）、`cursor?`。

**输出**为 `{ items: Asset[], next_cursor: string | null, quality: string, generated_at: datetime }`。`Asset` 含 `asset_ref`、`span_id`，以及有值时的 `asset_type?`、`asset_id?`、`asset_version?`、`asset_digest?`、`asset_source?`。有后续页时 `quality=partial`，否则为 `complete`。

**当前交互**为节点的「资产」页签，展示资产来源、版本及摘要。 [事件与资产面板](../console/src/pages/AgentObservability/SpanRecords.tsx)

### Run、Attempt、Span 响应字段

这些对象由存储查询构造，部分扩展字段随节点类型和采集覆盖变化。

| 对象 | 字段 | 类型或语义 |
| --- | --- | --- |
| Run | `run_id`、`service_unit_key`、`source_key`、`tenant_key`、`agent_key`、`chat_key`、`root_question_key`、`session_key` | 字符串身份，业务关联可能为空 |
| Run | `started_at`、`ended_at`、`status`、`quality`、`duration_us`、`terminal_fact_source` | 时间、状态、质量、耗时和终态来源，部分可空 |
| Run | `capture_enabled`、`content_capture_enabled` | 采集标志 |
| Run | `llm_calls`、`request_attempt_count`、`input_tokens_known_requests`、`output_tokens_known_requests`、`input_tokens`、`output_tokens`、`tool_calls`、`error_span_count` | 数值。模型调用和 Token 等可能为 null，具体表示采集覆盖 |
| Attempt | `attempt_id`、`run_id`、`attempt_index`、`predecessor_attempt_id`、`approval_request_key` | 身份、序号和可空的前驱及审批关联 |
| Attempt | `started_at`、`ended_at`、`status`、`duration_us` | 当前生命周期，未结束时结束时间可空 |
| Span | `span_id`、`run_id`、`attempt_id`、`parent_span_id`、`span_type`、`operation`、`kind`、`name`、`step_index`、`tool_key` | 节点身份、层级及类型。树使用 `parent_span_id` |
| Span | `started_at`、`ended_at`、`status`、`technical_status`、`has_error`、`error_type`、`quality`、`duration_us` | 时间、业务状态、技术状态及错误信息 |
| Span | `time_to_first_chunk_us`、`time_to_first_visible_text_us`、`input_tokens`、`output_tokens` | 已观测耗时与 Token，缺失时可空 |
| Span | `model_key`、`provider_key`、`request_model_key`、`response_model_key`、`model_key_source`、`streaming`、`finish_reason` | 模型、Provider 及响应信息 |
| Span | `model_input_state`、`model_input_es_doc_id`、`model_output_state`、`model_output_es_doc_id`、`tool_input_state`、`tool_input_es_doc_id`、`tool_output_state`、`tool_output_es_doc_id` | 按方向记录的内容采集状态与文档身份，可空 |
| LLM 扩展 | `usage_known?`、`total_tokens?`、`model_io_capture?`、`model_io_state?`、`model_io_input_state?`、`model_io_output_state?`、`model_io_input_es_doc_id?`、`model_io_output_es_doc_id?` | Usage 和模型内容元数据 |
| Provider 请求尝试扩展 | `request_attempt_index?`、`provider_http_status?`、`provider_request_id?`、`provider_error_summary?` | 序号和诊断信息，可空 |
| Tool / Guard 扩展 | `tool?` | 可含 `tool_key`、`tool_call_id`、`tool_execution_id`、`executor_kind`、`timeout_budget_ms`、`retry_index`、`exit_code` |
| Tool / Guard 扩展 | `hook?` | 可含 `hook_event`、`decision`、`failed`、`failure_reason`、`handlers[]`。Handler 可含 `handler_id`、`order`、`decision`、`failed`、`failure_type` |
| Guard（Jev）扩展 | `jev?` | 可含 `stage`（`user_input` / `shell`）、`action`（`allow` / `block` / `approval`）、`failed?`、`skipped?`、`reason_codes?`、`invalid_risks?`、`scores?`（风险项到 0-1 分值） |
| 其他 Span 扩展 | `subagent?`、`compaction_strategy?`、`context_before_tokens?`、`context_after_tokens?`、`checkpoint_id?` | 适用节点返回。SubAgent 可含 `business_subagent_key`、`mode`、`execution_agent_key`、`result_status` |

查询时计算 Run 的模型调用、请求尝试、工具调用和异常节点等摘要。模型逻辑调用与 Provider 请求尝试分别计数。Run 的 Token 汇总使用已结束请求尝试的已知 Token。两个方向均有值时，当前列表才显示相加后的 Token 数。 [存储查询](../src/swe/observability/store.py) · [执行记录](../console/src/pages/AgentObservability/index.tsx)

## 节点和审批内容

### 07 · GET /api/agent-observability/runs/{run_id}/spans/{span_id}/model-io

**输入**包含 `run_id`、`span_id` 和必填 `direction=input|output`。节点类型为 LLM。

**输出**为 `{ status: string, reason?: string, capture?: string, payload?: object, model_io_state?: string | null }`。成功时 `status=available`。`payload.version` 为快照版本，`boundary` 为 `model.call` 或 `model.request_attempt`。逻辑调用的输入含 `messages`、`args`、`kwargs`，Provider 尝试输入含 `kwargs`。输出含 `completeness=complete|partial` 及 `result`，结构随模型与适配器变化。

| 状态 | 可能的 reason |
| --- | --- |
| `available` | 正文已读取，空结果和部分输出由 payload 表达 |
| `pending` | `write_pending` |
| `not_saved` | `adapter_unsupported`、`capture_disabled`、`capture_dropped`、`oversize`、`capture_context_missing`、`snapshot_missing`、`unknown` |
| `unavailable` | `storage_unavailable` |

节点、关联或 ES 文档身份不匹配时可返回 HTTP 404。响应带 `Cache-Control: no-store`。 [模型输入输出面板](../console/src/pages/AgentObservability/ModelIO.tsx)

### 08 · GET /api/agent-observability/runs/{run_id}/spans/{span_id}/model-io/media

**输入**包含 `run_id`、`span_id`、必填 `direction=input|output` 和必填 `reference`（最长 4096 字符）。`reference` 来自已取得的模型快照。

**输出**为媒体文件的二进制响应，`Content-Type` 随文件类型而定，未知时可以是 `application/octet-stream`，带 `Cache-Control: no-store`。文件、快照引用或归属校验失败时可返回 404。页面通过 Fetch 读取媒体，并按用户操作展示。 [媒体组件](../console/src/pages/AgentObservability/ModelMedia.tsx)

### 09 · GET /api/agent-observability/runs/{run_id}/spans/{span_id}/tool-io

**输入**包含 `run_id`、`span_id` 和必填 `direction=input|output`。节点类型为 Tool。

**输出**成功时为 `{ status: "available", payload: { payload: unknown } }`。内层 `payload` 是工具参数或工具返回值。留存失败时为 `{ status: "not_saved", reason: string }`，例如 `capture_disabled`、`capture_dropped`、`oversize`。ES 无法读取时为 `{ status: "unavailable", reason: "storage_unavailable" | "document_missing" }`。响应带 `Cache-Control: no-store`。 [工具输入输出面板](../console/src/pages/AgentObservability/ToolIO.tsx)

### 10 · GET /api/agent-observability/runs/{run_id}/events/{event_id}/content

**输入**为 `run_id` 和 `event_id`。对应的事件必须是带 `approval_request_id` 的 `approval.requested` 或 `approval.resolved`。

**输出**成功时为 `{ status: "available", payload: { content: unknown } }`。缺少已知文档引用或内容超限时，返回 `{ status: "not_saved", reason: string }`，如 `oversize`。ES 无法读取时，返回 `{ status: "unavailable", reason: "storage_unavailable" | "document_missing" }`。错误关联可返回 404。响应带 `Cache-Control: no-store`。

当前界面在事件列表分别展示审批请求与决定的发生时间，点击「查看审批内容」后按各自的事件 ID 请求内容。 [事件与资产面板](../console/src/pages/AgentObservability/SpanRecords.tsx)

### 11 · GET /api/agent-observability/runs/{run_id}/spans/{span_id}/evidence

**输入**包含 `run_id`、`span_id`，以及 `max_bytes`（默认 32768，范围 32768–262144）、`cursor?`（最长 2048 字符）。

**输出**为 `{ items: Evidence[], generated_at: datetime }`。

| Evidence 字段 | 含义 |
| --- | --- |
| `evidence_ref`、`content_type?` | 证据身份和类型 |
| `chat_id?`、`message_id?`、`occurrence_id?`、`reference_id?` | 可用时返回的会话证据定位 |
| `status` | `available`、`pending`、`not_saved`、`compacted`、`unavailable`、`unresolved`、`truncated` |
| `message?` | 可直接返回时的结构化消息 |
| `message_chunk?`、`chunk_encoding?`、`chunk_offset?`、`content_bytes?` | 续读模式下的 URL-safe Base64 JSON 字节片段、编码 `base64url-json`、字节偏移和总字节数 |
| `truncated?`、`has_more?`、`next_cursor?` | 条目续读状态及游标 |

会话内容在续读期间变化时可以返回 409，响应超限时可返回 `413 evidence_response_too_large`。界面通过条目级游标继续加载，并追加正文片段。该接口读取关联会话正文证据，模型、工具和审批快照各自通过前述接口读取。 [正文证据组件](../console/src/pages/AgentObservability/SpanEvidence.tsx)

## 会话诊断

### 12 · GET /api/agent-observability/sessions/tenants

**输入**使用公共请求上下文，无 query 参数。

**输出**为 `{ items: string[] }`，用于会话列表的租户筛选。会话存储在不同部署模式下提供当前 Source 的候选租户或当前作用域租户。 [会话列表](../console/src/pages/AgentObservability/Sessions.tsx)

### 13 · GET /api/agent-observability/sessions

**输入**包含 `session_id?`、`title?`（各最长 1024 字符）、`tenant_id?`、`agent_id?`（各 1–256 字符）、`updated_from?`、`updated_to?`、`only_observed`（默认 false）、`limit`（默认 50，范围 1–200）、`cursor?`（最长 4096 字符）。

**输出**为 `{ items: Session[], next_cursor: string | null, history_total: number | null, generated_at: datetime }`。`Session` 包含 `chat_id`、`session_id`、`title`、`tenant_id`、`agent_id`、`source_id`、`updated_at`、`status`、`observation_status`。

使用 Session ID 搜索且首屏唯一匹配、无后续页时，当前页面可自动进入该 Chat 的时间线。 [会话列表](../console/src/pages/AgentObservability/Sessions.tsx)

### 14 · GET /api/agent-observability/sessions/{chat_id}/turns

**输入**包含必填 `chat_id`，以及 `cursor?`（最长 8192 字符）、`limit`（默认 50，范围 1–200）、`focus?`（问题 ID，最长 1024 字符）、`anomaly`（默认 false）、`include_summary`（默认 true）、`agent_id?`、`tenant_id?`（各 1–256 字符）。

**输出**

| 字段 | 类型与含义 |
| --- | --- |
| `chat` | Session 对象 |
| `observation_status`、`diagnostics_status`、`coverage_status` | 查询和覆盖状态，coverage 可空 |
| `items` | Turn[]，按会话业务顺序 |
| `next_cursor`、`generated_at` | 游标（可空）与生成时间 |
| `total_turn_count`、`filtered_turn_count`、`unlinked_run_count` | 统计值，可空 |
| `has_anomaly_filter` | 异常筛选是否生效 |

每个 Turn 含 `question_id`、`order`、`business_status`、`turn_status`、`observation_status`、`question_preview`、`created_at`、`runs[]`、`anomalies[]`、`anomaly_nodes[]`、`policy_blocked`、`user_stopped`、`has_anomaly`、`previous_question_id` 和 `next_question_id`。预览、创建时间和相邻问题身份可空。

- `runs[]` 的条目含 `obs_run_id`、`status`、`quality`、`capture_enabled`、`started_at`、`ended_at`、`error_span_count`、`anomalies[]`。
- `anomaly_nodes[]` 的条目含 `kind`、`name`、可空的 `duration_us`，以及导航所用的 `obs_run_id`、`attempt_id`、`span_id`。

当前时间线首屏请求摘要，后续翻页可设置 `include_summary=false`，并复用上次摘要。一个 Answer Turn 可关联多个 Run，异常节点可直接打开相应 Attempt 与 Span。 [会话时间线](../console/src/pages/AgentObservability/SessionTimeline.tsx)

### 15 · GET /api/agent-observability/sessions/{chat_id}/unlinked-runs

**输入**包含必填 `chat_id`，以及 `limit`（默认 100，范围 1–200）、`agent_id?`、`tenant_id?`（各 1–256 字符）、`cursor?`（最长 4096 字符）。

**输出**为 `{ chat: Session, observation_status: string, items: UnlinkedRun[], has_more: boolean, next_cursor: string | null, generated_at: datetime }`。条目包括 `obs_run_id`、`status`、`quality`、`capture_enabled`、`started_at`、`ended_at`、`session_id`、`question_id` 和 `reason`。身份以外的部分字段可空。

展开未关联执行区后调用。它返回可确认属于该 Chat、但无法关联到已留存 Answer Turn 的 Run。 [会话时间线](../console/src/pages/AgentObservability/SessionTimeline.tsx)

## 业务与性能总览

### 16 · GET /api/agent-observability/business-population

**输入**为可选 `start`、`end`。省略时使用截至当前的最近 24 小时。当前界面使用 Run 列表返回的统计窗口。

**输出**

| 字段 | 结构 |
| --- | --- |
| `population_source` | `{ business: string, runs: string, subagents: string }`，各总体的数据来源 |
| `window_start`、`window_end`、`generated_at`、`business_as_of`、`observability_as_of`、`subagents_as_of` | 时间戳。后两项可空 |
| `business` | `turn_count`、`by_turn_status`、`linked_turn_count`、`not_collected_count`、`pending_count`、`unresolved_count`、`unknown_count`、`capture_disabled_count`、`run_identity_coverage`、`observation_coverage` |
| `runs` | `population_source`、`status`、`settled_count`、`success_count`、`non_success_count`、`by_terminal_status`、`capture_enabled_count`、`capture_disabled_count`、`success_rate`、`unresolved_count` |
| `subagents` | `count`、`by_status`、`unresolved_count`、`has_more`、`status` |
| `items`、`items_has_more` | Turn 对照样本，字段含 `chat_id`、`session_id`、`question_id`、`turn_status`、`observation_status`、`obs_run_id?`、`run_status?`。布尔字段指示是否还有未随响应返回的样本 |
| `unresolved_runs`、`unresolved_runs_has_more` | 未匹配的 Run 样本，字段含 `obs_run_id`、`run_status`、`chat_id`、`session_id`、`question_id`、`reason`，以及是否还有样本的布尔值 |

覆盖率、成功率使用 0–1 比例，分母为空或数据不可用时可为 null。总览中的业务、Run 和 SubAgent 数据可以有各自的可用状态。 [总览面板](../console/src/pages/AgentObservability/RunOverview.tsx)

### 17 · GET /api/agent-observability/performance

**输入**为可选 `start`、`end`（默认最近 24 小时，窗口最长 31 天）、`source_id`（可重复，受 Source 限定）、`status`（Span 状态）、`run_status`、`span_type`、`operation`。当前总览只传时间窗。候选过多时可返回 `422 range_too_large`。

**输出**

| 字段 | 结构 |
| --- | --- |
| `population_source` | `observed_ended_spans` |
| `window_start`、`window_end`、`generated_at`、`sample_start_at`、`sample_end_at` | 统计窗口与样本时间，样本边界可空 |
| `sample_count`、`run_count`、`run_status_filter` | 样本数、Run 数和可空的 Run 状态过滤值 |
| `sample_quality` | `{ status, query_complete, span_quality_counts: { complete, partial, unknown } }` |
| `run_elapsed_us`、`active_duration_us`、`duration_us` | 各自包含 `known_count`、`p50`、`p95`、`p99` |
| `agent_loops` | `known_count`、`total`、`p50`、`p95` |
| `tool_failures` | `count`、`sample_count`、`cancelled_count`、`rate`。失败率的分母排除取消节点 |
| `llm` | `call_count`、`request_attempt_count`、`usage_known_count`、`input_tokens_known_count`、`output_tokens_known_count`、`usage_coverage`、`first_chunk_us`、`ttft_us`、`first_visible_text_us`。三个耗时对象均有 `known_count`、`p50`、`p95`、`p99` |
| `by_span_type` | `{ span_type: string, count: number }[]` |

分位数在无已知样本时可为 null。比率使用 0–1 比例。`ttft_us` 和 `first_chunk_us` 当前使用相同的请求尝试样本。业务与性能两项请求在展开总览后独立加载和失败。 [总览面板](../console/src/pages/AgentObservability/RunOverview.tsx)

## 运维辅助接口

当前页面业务组件没有直接调用以下两个接口。

| 方法与路径 | 输入 | 输出 |
| --- | --- | --- |
| `GET /api/agent-observability/capabilities` | 公共授权上下文，无额外 query | `{ capture_enabled: boolean, storage_configured: boolean, storage_ready: boolean, queue_events: number, queue_bytes: number, max_event_bytes: number }` |
| `GET /api/agent-observability/health` | Admin 授权，无额外 query | `{ capture_enabled: boolean, storage_ready: boolean, dropped_events: number | null, generated_at: datetime }` |

## 页面路由和联调示例

| Console 页面路由 | 当前交互 |
| --- | --- |
| `/agent-observability/runs` | 执行记录。URL 保留筛选、精确 ID 查询和分页状态 |
| `/agent-observability/runs/{run_id}` | Run 详情。`attempt` 和 `span` 支持节点深链接 |
| `/agent-observability/sessions` | 会话列表与筛选 |
| `/agent-observability/sessions/{chat_id}` | 会话诊断时间线。`focus` 定位问题，`anomaly=true` 筛异常，可携带 `tenant_id`、`agent_id` |
| `hideMenu=true` | 上述页面支持的嵌入参数，导航时沿用 |

执行树首批一般加载 200 个 Span。搜索及祖先接口可定位分页尚未加载的节点。打开模型或工具详情默认请求输入，切换方向再单独加载输出。审批正文在点击查看后加载。切换 Source 或节点时，界面用相应请求上下文隔离已显示的数据及迟到响应。

```http
GET /api/agent-observability/runs?status=waiting_approval&limit=50
GET /api/agent-observability/runs/11111111-1111-4111-8111-111111111111?attempt_id=22222222-2222-4222-8222-222222222222&span_limit=200
GET /api/agent-observability/runs/11111111-1111-4111-8111-111111111111/spans/33333333-3333-4333-8333-333333333333/tool-io?direction=output
```

工具输出成功响应示例。

```json
{
  "status": "available",
  "payload": {
    "payload": { "items": [], "count": 0 }
  }
}
```

ES 暂未找到工具正文时的响应示例。

```json
{
  "status": "unavailable",
  "reason": "document_missing"
}
```
