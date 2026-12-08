# 会话元数据迁移历史记录

`mysql-metadata` 元数据迁移已经完成。一次性迁移 CLI、导入实现和对应测试已从代码库移除，本页及[部署手册](../../docs/deployment/conversation_nas_mysql_migration.md)仅保留历史背景，不能再按其中命令执行迁移或导出。

在线 Chat metadata repository、workspace scope 绑定，以及 NAS 上的 Session 正文和归档读写仍由应用运行时使用。运行时配置和排查入口见 [conversation-storage runtime](../../src/swe/app/conversation_storage/runtime.py)。

旧 bundle 存储及迁移命令已移除。`SWE_CONVERSATION_STORAGE_AUTHORITY=mysql` 和 `--mode bundle` 不再受支持。现场 MySQL、共享 NAS、锁及回退需事先演练。

审批审计和 Run/Attempt 追踪随 NAS 会话执行路径工作。原 bundle 历史读取器已删除，业务轮次覆盖率由 observability 的 MySQL 会话查询提供，不再依赖该读取器；会话存储调用失败时仍可能返回 HTTP 503（`_storage_call` 捕获 `StorageError`/`OSError`/`RuntimeError`/`MySQLError`）。用户问题通过已持久化的轮次准入记录核验，新捕获的工具和答案证据通过会话或归档中的签名关联读取。既有 NAS 摘要引用按 Chat、Session、消息 ID 和内容摘要定位。迁移涉及已登记的 workspace 根或 authority 变更时，还须按独立 Agent 可观测正文证据运维流程执行停机 rebind。 [独立 Agent 可观测正文证据运维](../../docs/deployment/agent-observability-operations.md)
