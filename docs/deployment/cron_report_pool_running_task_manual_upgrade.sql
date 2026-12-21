-- 领取运行中的报告执行记录，供 Monitor 结算子任务终态。
-- 首次建表 SQL 已创建此索引，已有同名索引时先核对列顺序。
ALTER TABLE swe_cron_report_pool_tasks
  ADD INDEX idx_report_pool_running_task (status, trace_id, task_id);
