-- 适用于已经有五列 idx_report_pool_source_queue 的库。先核对 SHOW INDEX。
ALTER TABLE swe_cron_report_pool_tasks
  DROP INDEX idx_report_pool_source_queue,
  ADD INDEX idx_report_pool_source_queue
    (source_id, status, job_level DESC, enqueue_time, id, skill_id);
