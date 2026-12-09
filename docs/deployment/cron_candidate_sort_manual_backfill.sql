-- 可选：索引增量完成后，按来源回填仍在队列内的旧版新版协议执行排序键。
-- 将下面的值改为实际来源 ID。先核对 SELECT 返回的候选数量，再执行 UPDATE。
-- 仅回填只有一个当前成员关系、且执行元数据指向同一批次的原生批执行。
-- 不覆盖现有排序键、执行状态、资格水位或租约。
SET @cron_sort_source_id = 'replace-me';

CREATE TEMPORARY TABLE cron_candidate_batch_rank ENGINE=InnoDB AS
SELECT b.batch_id, MIN(i.queue_order) AS first_queue_order,
       (SELECT MIN(t.created_at)
        FROM swe_cron_managed_trigger_receipts t
        WHERE t.batch_id=b.batch_id AND t.source_id=@cron_sort_source_id
          AND t.kind='batch' AND t.status='accepted') AS received_at
FROM swe_cron_managed_batch_members b
JOIN swe_cron_execution_runs i ON i.execution_id=b.initial_execution_id
WHERE EXISTS (
    SELECT 1 FROM swe_cron_managed_batch_members m
    WHERE m.batch_id=b.batch_id AND m.source_id=@cron_sort_source_id
)
GROUP BY b.batch_id;

CREATE TEMPORARY TABLE cron_candidate_rank_targets ENGINE=InnoDB AS
SELECT r.execution_id, m.batch_id, q.first_queue_order, q.received_at
FROM swe_cron_execution_runs r
JOIN swe_cron_managed_batch_members m
  ON m.current_execution_id=r.execution_id AND m.source_id=r.source_id
JOIN cron_candidate_batch_rank q ON q.batch_id=m.batch_id
WHERE r.source_id=@cron_sort_source_id
  AND r.kind='batch' AND r.status IN ('queued','dispatching','accepted','dispatch_failed')
  AND r.dispatch_sort_complete=0
  AND JSON_UNQUOTE(JSON_EXTRACT(r.dispatch_meta_json,'$.protocol'))='scheduler_managed_v1'
  AND JSON_UNQUOTE(JSON_EXTRACT(r.dispatch_meta_json,'$.batch_id'))=m.batch_id
  AND q.received_at IS NOT NULL
  AND (JSON_EXTRACT(r.dispatch_meta_json,'$.batch_created_at') IS NULL
       OR JSON_EXTRACT(r.dispatch_meta_json,'$.batch_queue_order') IS NULL)
  AND NOT EXISTS (
      SELECT 1 FROM swe_cron_managed_batch_members other
      WHERE other.current_execution_id=r.execution_id AND other.source_id=r.source_id
        AND other.batch_id<>m.batch_id
  );

SELECT COUNT(*) AS proposed_backfill FROM cron_candidate_rank_targets;

UPDATE swe_cron_execution_runs r
JOIN cron_candidate_rank_targets q ON q.execution_id=r.execution_id
JOIN swe_cron_managed_batch_members m
  ON m.current_execution_id=r.execution_id AND m.source_id=r.source_id
 AND m.batch_id=q.batch_id
SET r.dispatch_meta_json=JSON_SET(
    r.dispatch_meta_json,
    '$.batch_created_at', COALESCE(
        JSON_EXTRACT(r.dispatch_meta_json,'$.batch_created_at'),
        CAST(JSON_QUOTE(CAST(q.received_at AS CHAR)) AS JSON)
    ),
    '$.batch_queue_order', COALESCE(
        JSON_EXTRACT(r.dispatch_meta_json,'$.batch_queue_order'),
        CAST(q.first_queue_order AS JSON)
    )
)
WHERE r.source_id=@cron_sort_source_id
  AND JSON_UNQUOTE(JSON_EXTRACT(r.dispatch_meta_json,'$.batch_id'))=m.batch_id
  AND r.status IN ('queued','dispatching','accepted','dispatch_failed')
  AND r.dispatch_sort_complete=0;

DROP TEMPORARY TABLE cron_candidate_rank_targets;
DROP TEMPORARY TABLE cron_candidate_batch_rank;
