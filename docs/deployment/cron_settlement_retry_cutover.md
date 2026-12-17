# 批次自动重试切换检查

切换窗口内先停止旧 Scheduler 实例的结算和重试写入，避免旧版先结算而新版无法再判定。记录切换时间和来源重试上限。SWE 与 Monitor 可以继续回写结果，未结算执行由新版接手。

## 一次性核对存量

在旧实例停止后，按来源和旧版有效时间范围绑定以下参数，时间使用 UTC。过渡版按北京时间当天零点至次日零点，较早的无限期版本按实际待核对范围分段。仅对切换前已结算的失败执行做一次只读盘点。

```sql
SELECT m.batch_id, m.member_id, m.current_execution_id, m.business_attempt,
       p.batch_paused, r.status, r.finished_at, r.settled_at, r.settled_error_code
FROM swe_cron_managed_batch_members m
JOIN swe_cron_execution_runs r ON r.execution_id = m.current_execution_id
JOIN swe_cron_managed_trigger_receipts p
  ON p.batch_id = m.batch_id AND p.source_id = m.source_id
WHERE m.source_id = ? AND p.kind = 'batch' AND p.status = 'accepted'
  AND r.settled_status = 'error' AND m.business_attempt < ?
  AND JSON_UNQUOTE(JSON_EXTRACT(r.dispatch_meta_json,'$.protocol')) = 'scheduler_managed_v1'
  AND COALESCE(IF(r.status = 'error', r.finished_at, r.settled_at), r.settled_at) >= ?
  AND COALESCE(IF(r.status = 'error', r.finished_at, r.settled_at), r.settled_at) < ?
ORDER BY m.batch_id, m.member_id;
```

结果是候选清单。逐项核对最新定义、队列有效性、单任务暂停、历史归属及模型失败规则，排除终态错误、超时、已清理和已达上限的执行。不要将清单整批重跑，也不要清空结算字段。

## 启用与回退

启动新版 Scheduler 后，使用原有人工批重试预览核对仍需衔接的成员。只对当前执行 ID 仍与清单一致、确实符合原自动重试条件且已到期的成员提交一次，保留请求 ID 便于幂等重放。暂停批次在恢复后再核对。确认成员指针已前进一次，原失败记录保留，没有重复排队。

观察结算失败日志、未结算积压及批次恢复后的派发情况。回退时先停新版，再启动同一版本的旧实例。旧版本会重新按其扫描窗口与当时的重试上限评估历史失败，回退前核对可能重新入队的成员。
