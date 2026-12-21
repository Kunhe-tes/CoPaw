-- 已有共库：为主执行成功、异步状态待结算的候选查询增加联合索引。
-- 新库由 cron_tables.sql 创建此索引；已有同名索引时先核对列顺序。
ALTER TABLE swe_cron_executions
  ADD INDEX idx_execution_async_candidates (status, async_status);
