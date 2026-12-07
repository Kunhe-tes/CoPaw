# Agent 可观测 MySQL 建表与日志入库

SWE 输出元数据日志，外部采集器直接写 MySQL 目标表，Console 查询已入库数据。运行路径不使用 inbox、SWE 投影器或 NAS 正文。完整字段说明见[日志与采集契约](../agent-observability-events.md)。

## 表结构

在 `SWE_DB_NAME` 选中的应用数据库执行[四表 DDL](../../scripts/sql/agent_observability_schema.sql)。DDL 创建 `swe_agentobs_runs`、`swe_agentobs_attempts`、`swe_agentobs_spans`、`swe_agentobs_events`。SWE 使用已有 `SWE_DB_*` 配置查询这些表，不增加观测专用连接。

## 采集器写入

1. 从 stdout 还原完整行，筛选 `^AGENTOBS `，移除一次前缀和行结束符，并解析 JSON。
2. 校验 `schema_version=2`、`record_type`、必需字段和类型。未知版本或记录类型应拒绝并保留原始日志供采集平台重试或诊断。
3. 对 `run_snapshot`、`attempt_snapshot`、`span_snapshot`，按稳定实体 ID 对目标表完整 UPSERT。每条记录都覆盖目标行全部映射列，空值写 SQL `NULL`。
4. 对 `fact_event`，使用 `event_id` 主键幂等插入。重复 event ID 不产生新事实。
5. 同一租户的记录由同一 Pod 按产生日志顺序串行处理。采集器不合并事件、不维护实体版本、不依赖跨 Pod 状态冲突解决。

列映射、稳定身份、ES 文档 ID 及失败边界以[字段契约](../agent-observability-events.md)和[DDL](../../scripts/sql/agent_observability_schema.sql)为准。采集数据库账号只需获得四张目标表所需的直接写入权限。

SWE 输出的时间已转换为可直接绑定到 MySQL `DATETIME(6)` 的北京时间，例如 UTC 时间 `2026-12-07T11:04:08.517000Z` 输出为 `2026-12-07 19:04:08.517000`。可空时间字段保持 SQL `NULL`，输出的时间字符串随完整 JSON 保留在 `metadata_text`。

## 查询与范围

Run API 读取当前 Source 下所有租户的 Run。Source 过滤由请求上下文确定，拒绝跨 Source 查询。Run 详情、审批 Event 和正文读取继续验证 Run 与 Attempt、Span、Event 的关联。

健康接口 `storage_ready` 检查四表、必需列和查询索引。Run 状态只来自 Runs 行，详情统计由查询时读取的节点数据计算。
