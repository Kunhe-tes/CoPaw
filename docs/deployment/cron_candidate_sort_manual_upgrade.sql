-- 在部署包含新候选查询的 Scheduler 前，对共库增加排序生成列和索引。
-- 先核对 SHOW CREATE TABLE 与 SHOW INDEX；新建库的完整脚本已包含这些定义。
-- 生成列沿用现有冻结参数，缺值执行仍由原批次关系计算顺位。
-- 在部署流程选定的窗口执行，建索引会读取现有运行记录。
ALTER TABLE swe_cron_execution_runs
  ADD COLUMN dispatch_sort_lane TINYINT GENERATED ALWAYS AS (CASE WHEN dispatch_lane='urgent' THEN 0 ELSE 1 END) VIRTUAL COMMENT '加急优先排序键',
  ADD COLUMN dispatch_sort_follow BIGINT GENERATED ALWAYS AS (CASE WHEN JSON_VALID(dispatch_meta_json) THEN CASE WHEN JSON_TYPE(JSON_EXTRACT(dispatch_meta_json,'$.batch_follow_level'))='INTEGER' THEN CAST(JSON_UNQUOTE(JSON_EXTRACT(dispatch_meta_json,'$.batch_follow_level')) AS SIGNED) ELSE 0 END ELSE 0 END) VIRTUAL COMMENT '批次关注等级排序键',
  ADD COLUMN dispatch_sort_batch_at VARCHAR(64) COLLATE utf8mb4_bin GENERATED ALWAYS AS (CASE WHEN JSON_VALID(dispatch_meta_json) THEN CASE WHEN JSON_TYPE(JSON_EXTRACT(dispatch_meta_json,'$.batch_created_at'))='STRING' AND CHAR_LENGTH(JSON_UNQUOTE(JSON_EXTRACT(dispatch_meta_json,'$.batch_created_at'))) <= 64 THEN JSON_UNQUOTE(JSON_EXTRACT(dispatch_meta_json,'$.batch_created_at')) END END) VIRTUAL COMMENT '批次时间排序键，缺元数据时为空',
  ADD COLUMN dispatch_sort_batch_order BIGINT UNSIGNED GENERATED ALWAYS AS (CASE WHEN JSON_VALID(dispatch_meta_json) THEN CASE WHEN JSON_TYPE(JSON_EXTRACT(dispatch_meta_json,'$.batch_queue_order'))='INTEGER' THEN CAST(JSON_UNQUOTE(JSON_EXTRACT(dispatch_meta_json,'$.batch_queue_order')) AS UNSIGNED) END END) VIRTUAL COMMENT '批次队列顺位，缺元数据时为空',
  ADD COLUMN dispatch_sort_complete TINYINT GENERATED ALWAYS AS (CASE WHEN dispatch_sort_batch_at IS NULL OR dispatch_sort_batch_order IS NULL THEN 0 WHEN JSON_TYPE(JSON_EXTRACT(dispatch_meta_json,'$.batch_follow_level')) IS NULL OR JSON_TYPE(JSON_EXTRACT(dispatch_meta_json,'$.batch_follow_level'))='INTEGER' THEN 1 ELSE 0 END) VIRTUAL COMMENT '已有完整冻结排序键的候选分区',
  ADD INDEX idx_managed_execution_candidate_sort (source_id, provider_id, model_id, dispatch_sort_complete, dispatch_sort_lane, dispatch_sort_follow DESC, dispatch_sort_batch_at, dispatch_sort_batch_order, dispatch_order, queue_order);
