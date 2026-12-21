-- 个人报告池按在途状态和近期未使用的终态结果发现需要调节容量的渠道。
-- 已有同名索引时先核对列顺序。新库由首次建表 SQL 创建本索引。
ALTER TABLE swe_cron_report_pool_tasks
  ADD INDEX idx_report_pool_feedback_scope (status, worker_feedback_used, finished_at, source_id);
