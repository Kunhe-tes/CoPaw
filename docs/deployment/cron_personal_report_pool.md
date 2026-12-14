# 个人报告池部署

Scheduler 按渠道共享并发额度。调度循环轮流领取各客户经理的任务，在数据库内预占容量后并发调用外部报告生成接口。派发中和执行中的任务都占用额度。

上线前在 Scheduler 与 Monitor 共用的 MySQL 业务库中执行 [个人报告池首次建表 SQL](cron_personal_report_pool_create.sql)。执行前确认已有批调度策略表 `swe_cron_dispatch_model_worker_policy`。

| 环境 | `SCHEDULER_REPORT_POOL_EXTERNAL_BASE_URL` |
| --- | --- |
| ST | `http://agentframework.paasst.cmbchina.cn` |
| PRD | `http://agentframework.paas.cmbchina.cn` |

脚本创建入队表和执行表，并登记 `RMASSIST / report_pool / default` 的空策略配置，重复执行保留已有配置。首次入队前，在 RMASSIST 渠道进入「批调度看板（新）→ 个人报告池 → 个人报告池配置」，选择默认策略、按需设置时段并保存。默认策略留空期间，调度器会使用运行时兜底策略。

Scheduler 只有在 `SCHEDULER_REPORT_POOL_EXTERNAL_BASE_URL` 非空且数据库连接成功时才启动报告池调度循环。注册请求需提供 `factory_trace_id`，Scheduler 会将其复制到每条个人报告任务记录，并在调用外部报告生成接口时通过 `x-b3-traceid` Header 传递，同时发送 `Content-Type: application/json`。
