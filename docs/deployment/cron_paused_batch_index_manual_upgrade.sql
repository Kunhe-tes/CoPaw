-- Worker 容量反馈按渠道读取已受理且已暂停的批次，再用 batch_id 关联成员。
-- 已有索引时核对定义，新建库已由完整建表 SQL 建好本索引。
ALTER TABLE swe_cron_managed_trigger_receipts
  ADD INDEX idx_managed_trigger_paused (source_id, kind, status, batch_paused, batch_id);
