-- 存量库先核对索引列顺序，已有相同索引时跳过。新库由完整建表脚本创建。
ALTER TABLE swe_cron_report_pool_tasks
  ADD INDEX idx_report_pool_source_skill_time (source_id, skill_id, enqueue_time);
