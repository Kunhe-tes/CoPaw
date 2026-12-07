# Agent 可观测首次安装

本文适用于新环境。历史 inbox、SWE 投影器和 NAS 原文方案已废止。

## MySQL

使用 SWE 已配置的 `SWE_DB_*` 应用数据库，由 DBA 执行[四表 DDL](../../scripts/sql/agent_observability_schema.sql)。该脚本只创建 Runs、Attempts、Spans 和 Events，不执行生产数据迁移或历史回填。

应用部署继续使用现有数据库配置。启动后检查 `/agent-observability/health` 的 `storage_ready`。未创建四张表或缺少合同索引时，健康结果会显示未就绪。

## 日志采集

采集器读取 SWE stdout，筛选 `AGENTOBS ` 行并解析 schema version 2 JSON。按 `record_type` 将 Run、Attempt、Span 快照完整 UPSERT 到对应表，按 `event_id` 幂等插入 Event。详情和列映射见[日志与采集契约](../agent-observability-events.md)。采集器按同一租户、同一 Pod 的产生日志顺序串行写入。

## Elasticsearch 与开关

配置 `SWE_CONTENT_ELASTICSEARCH_URL` 和 `SWE_CONTENT_ELASTICSEARCH_INDEX_TEMPLATE`，默认索引模板名为 `swe-content-v1`。安装[共享正文索引映射](../superpowers/specs/elasticsearch-content-index-template.json)，保留 `dynamic: strict` 和 `payload` 的 `enabled: false`，使不同模型、工具和审批原始结构可安全共存于共享索引。ES 平台还需把 SWE 的 `/{SWE_CONTENT_ELASTICSEARCH_INDEX_TEMPLATE}/_doc/{id}` 逻辑入口按 `partition_at` 路由至匹配 `index_patterns` 的 UTC 日分区物理索引；Elasticsearch 6.6 的模板不会单独提供这套路由。模型、工具和审批请求输入类文档请求体上限为 16 MiB，模型、工具和审批决定输出类文档上限为 4 MiB。超过上限不写入、不截断正文。部署阶段先保持 `SWE_AGENTOBS_ENABLED=false` 和 `SWE_AGENTOBS_CONTENT_ENABLED=false`。启用元数据后再按需打开正文采集。统一正文开关受元数据总开关约束，控制模型、工具和审批正文。

## 验收

确认健康接口显示 `storage_ready=true`，然后用当前 Source 的管理员账号发起执行中、审批等待和终态 Run。Run 行入库后应立即出现在 Console，列表覆盖当前 Source 的所有租户。读取正文时检查 Run、Span 或 Event 关联、当前 Source 和 ES 文档身份。
