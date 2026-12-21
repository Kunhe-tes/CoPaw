-- 个人报告池按渠道和时间窗口查询尚未用于容量调整的终态记录。
-- 首次建表已包含该索引，已有库执行前请核对索引名和列顺序。
ALTER TABLE swe_cron_report_pool_tasks
  ADD INDEX idx_report_pool_feedback_source (source_id, status, worker_feedback_used, finished_at);
