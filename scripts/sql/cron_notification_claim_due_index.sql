-- 已有共库：确认 swe_cron_executions 已有 need_notification 后执行。
-- 新库由 cron_tables.sql 建索引，已有同名索引时先核对列顺序。
ALTER TABLE swe_cron_executions
  ADD INDEX idx_notification_claim_due (
    notification_status, status, async_status, need_notification,
    notification_due_at
  );
