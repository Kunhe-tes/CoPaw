# 个人报告池部署

Scheduler 按渠道共享并发额度。同一渠道先派发等级高的任务，同等级按入队时间和任务记录 ID 升序领取。在同一数据库事务内按可用额度批量领取并预占容量，提交后并发调用外部报告生成接口。派发中和执行中的任务都占用额度，派发失败或 Monitor 回填终态后释放额度。

领取到任务后继续下一轮扫描。整轮未领取到任务时等待 1 秒再扫描。过期领取恢复和自动重试扫描仍每 2 秒检查一次。

自动重试只处理符合条件的 Prompt 类子任务失败。手动重试支持所有失败类型，派发结果未知时需先核实原任务状态，再单条确认重试。

已有报告池表可以在部署前手工补充渠道队列索引。

```sql
ALTER TABLE swe_cron_report_pool_tasks
ADD INDEX idx_report_pool_source_queue (source_id, status, job_level DESC, enqueue_time, id);
```

上线前在 Scheduler 与 Monitor 共用的 MySQL 业务库中执行 [个人报告池首次建表 SQL](cron_personal_report_pool_create.sql)。执行前确认已有批调度策略表 `swe_cron_dispatch_model_worker_policy`。

| 环境 | `SCHEDULER_REPORT_POOL_EXTERNAL_BASE_URL` |
| --- | --- |
| ST | `http://agentframework.paasst.cmbchina.cn` |
| PRD | `http://agentframework.paas.cmbchina.cn` |

脚本创建入队表和执行表，并登记 `RMASSIST / report_pool / default` 的空策略配置，重复执行保留已有配置。首次入队前，在 RMASSIST 渠道进入「批调度看板（新）→ 个人报告池 → 个人报告池配置」，选择默认策略、按需设置时段并保存。默认策略留空期间，调度器会使用运行时兜底策略。

Scheduler 只有在 `SCHEDULER_REPORT_POOL_EXTERNAL_BASE_URL` 非空且数据库连接成功时才启动报告池调度循环。注册请求需提供 `factory_trace_id`，Scheduler 会将其复制到每条个人报告任务记录，并在调用外部报告生成接口时通过 `x-b3-traceid` Header 传递，同时发送 `Content-Type: application/json`。
