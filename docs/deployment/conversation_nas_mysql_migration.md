# NAS 会话元数据迁移历史记录

会话 Chat 元数据迁移已完成。仓库中的一次性迁移 CLI、导入实现和导出实现已移除，本文件不再作为操作手册使用。

在线服务仍通过 `SWE_CONVERSATION_STORAGE_AUTHORITY=mysql-metadata` 使用 MySQL Chat metadata repository，并在 NAS 上读写 Session 正文和归档。部署 schema 以 [MySQL metadata install SQL](../../scripts/sql/conversation_mysql_metadata_install.sql) 和现行部署配置为准。

若需要处理已切换环境中的 Chat 或 workspace 问题，请检查服务单元、tenant/source/agent scope、workspace 绝对路径和目标数据库中的登记状态。运行时拒绝将含旧本地会话数据的未登记 workspace 自动绑定，相关检查见 [runtime.py](../../src/swe/app/conversation_storage/runtime.py)。
