# Agent 可观测运维

SWE 输出 `AGENTOBS ` 前缀的单行 schema version 2 JSON。外部采集器将完整 Run、Attempt、Span 快照直接 UPSERT 到四张 MySQL 目标表，并按 `event_id` 幂等插入 Event。详见[日志与采集契约](../agent-observability-events.md)。

正文读取使用 `POST /<正文索引入口>/_doc/_search` 的 `ids` 查询，入口须覆盖相关物理分区；重复文档或分片失败按存储不可用处理。搜索依赖索引刷新，新入队正文可能短暂显示待写入。

## MySQL 检查

通过 `/agent-observability/health` 检查 `capture_enabled` 和 `storage_ready`。`storage_ready=false` 表示四张表、必需列或合同索引未满足。Run 列表仅基于已入库的 Runs 行，不从会话状态推导执行结果。Run 详情中的模型调用、Token 与异常节点数由查询时读取的 Span 计算。

采集写入失败由日志采集平台按原始记录重试。快照使用稳定实体 ID，重复 UPSERT 会覆盖同一行；Event 使用稳定 `event_id`，重复插入不会重复生成事实。查询问题优先核对四张目标表的行、Source 身份、记录字段映射和采集器参数化 SQL。

## Elasticsearch 正文

`SWE_AGENTOBS_CONTENT_ENABLED` 控制模型、工具和审批原始内容，并受 `SWE_AGENTOBS_ENABLED` 总开关约束。ES 入队成功不是持久化回执。详情读取会直接检查 ES 文档、内容身份和当前 Source，并区分未采集、超限、缺文档和存储不可用。

ES 超时或缺文档不会改变 Agent 业务结果，也不会触发 MySQL 状态回写。新内容由后续 Run 的准入开关决定。按现有 ES 平台保留策略管理索引，历史内容不执行迁移或回填。

## Source 与正文授权

Run 列表只接受当前请求 Source，展示该 Source 下的所有租户。Run 详情及正文 API 复核当前 Source 和 MySQL 中的 Run、Span 或 Event 关系，并核对 ES 文档身份。其他 Source 或伪造的文档身份应返回未找到。
