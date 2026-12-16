-- 自动未读阈值暂停扫描，按暂停原因和管理就绪状态筛选候选。
-- 新库由完整建表 SQL 创建此索引，已有同名索引时先核对列顺序。
ALTER TABLE swe_cron_job_states
  ADD INDEX idx_managed_state_auto_pause (pause_reason, management_status, auto_paused_at, job_id);
