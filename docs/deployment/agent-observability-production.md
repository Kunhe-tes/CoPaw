# SWE Agent 可观测生产部署

本指南使用 MySQL 应用库保存观测元数据，Elasticsearch 保存模型、工具和审批原始正文。采集链路为 `SWE stdout → 外部日志采集器 → Runs / Attempts / Spans / Events`。旧 inbox、SWE 投影器和 NAS 原文方案已废止。

## MySQL 与服务配置

DBA 在 `SWE_DB_NAME` 指定的应用数据库执行[四表 DDL](../../scripts/sql/agent_observability_schema.sql)。SWE 和采集器复用现有 `SWE_DB_*` 数据库配置。生产部署不要求迁移旧观测数据或回填历史日志。

## Elasticsearch

配置 `SWE_CONTENT_ELASTICSEARCH_URL`、`SWE_CONTENT_ELASTICSEARCH_INDEX_TEMPLATE`，以及部署环境需要的认证 Secret。安装[共享正文索引映射](../superpowers/specs/elasticsearch-content-index-template.json)，保留 `dynamic: strict` 和 `payload` 的 `enabled: false`。正文载荷包含模型、工具和审批的不同原始结构，禁用其子字段映射可避免不同载荷形状在共享索引中发生动态映射冲突。映射须接纳 `doc_kind`、稳定内容身份、`partition_at`、`occurred_at` 和原始 `payload`。

ES 平台需将 SWE 写入的逻辑入口 `/{SWE_CONTENT_ELASTICSEARCH_INDEX_TEMPLATE}/_doc/{id}` 按文档 `partition_at` 路由到对应 UTC 自然日的物理索引，并让物理索引名匹配模板 `index_patterns`（默认 `swe-content-v1-*`）。在 Elasticsearch 6.6 中安装共享映射模板本身不会创建该逻辑入口或按 `partition_at` 路由；部署时需同时配置平台的入口路由和日分区策略，并验收写入后可按同一逻辑入口读取。

SWE 写入的 `partition_at` 以 UTC 表示，格式为 `yyyy-MM-dd'T'HH:mm:ss`，例如 `2026-11-30T17:00:00`。路由端按 UTC 解释这个字段。

模型、工具和审批请求输入类文档请求体上限为 16 MiB。模型、工具输出和审批决定文档上限为 4 MiB。超过上限时跳过写入，不截断正文。

ES 写入使用有界异步队列。采集状态和文档 ID 会进入 MySQL 快照或 Event，但队列接受不代表 ES 已持久化。读取时以 ES 实际结果和文档身份校验为准。

升级输入 Token 分布功能前，先更新共享正文索引模板，并通过 `PUT /<物理索引>/_mapping/_doc` 在仍接收写入的现有日分区索引添加同样的 `model_input_bytes` 字段。严格映射会拒绝包含未声明字段的写入。新分区使用更新后的模板。分布查询只读取已保存的分类计数，缺少计数的历史快照会被跳过。

## 灰度顺序

| 阶段 | 设置与验收 |
| --- | --- |
| 默认关闭 | `SWE_AGENTOBS_ENABLED=false`、`SWE_AGENTOBS_CONTENT_ENABLED=false` |
| 元数据 | 打开 `SWE_AGENTOBS_ENABLED`，检查 `/agent-observability/health` 的 `storage_ready`，确认 Run 快照被采集器直接写入四表 |
| 原始正文 | 打开 `SWE_AGENTOBS_CONTENT_ENABLED`，检查模型、工具和审批内容读写、超限状态及 ES 故障状态 |
| Console | 使用当前 Source 管理员检查所有租户的 Run、审批事件时间线和节点正文，并验证跨 Source 请求被拒绝 |

MySQL 或 ES 单侧不可用时，Agent 业务执行继续。元数据失败由采集器重试原始快照或同一 `event_id`。ES 内容缺失或读取故障由详情 API 显示当前读取结果，不触发数据库回写或恢复任务。Console 变更应在当前浏览器和真实 Chromium 108 或对应 360 内核验收，覆盖适用的 `hideMenu=true` 嵌入场景。
