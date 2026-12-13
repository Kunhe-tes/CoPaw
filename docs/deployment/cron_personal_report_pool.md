# 个人报告池部署

个人报告池表由 Scheduler 管理。上线前先配置 Scheduler 数据库和外部报告服务基址，再运行一次专用迁移命令。

| 环境 | `SCHEDULER_REPORT_POOL_EXTERNAL_BASE_URL` |
| --- | --- |
| ST | `http://agentframework.paasst.cmbchina.cn` |
| PRD | `http://agentframework.paas.cmbchina.cn` |

迁移命令从 Scheduler 包目录运行：

```bash
python -m scheduler.migrate_report_pool --apply
```

命令创建入队表和执行表，为已有执行表补充 `worker_feedback_used` 和 `dispatch_token`，并为已有默认模型池配置创建对应的 `report_pool/default` 策略行。可重复执行。Scheduler 与 Monitor 使用共库，Console 通过接口读取报告池数据。

Scheduler 只有在 `SCHEDULER_REPORT_POOL_EXTERNAL_BASE_URL` 非空且数据库连接成功时才启动报告池调度循环。外部接口请求只发送 `Content-Type: application/json`，不配置额外鉴权 Header。
