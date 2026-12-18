# 新版模型池领取日志实施计划

> 在主线程按仓库工具映射执行。改动交付边界为 Scheduler 观测日志和对应的测试。

生产排查时能按扫描 ID 查到整轮和单池的成功领取数、候选页数、各阶段耗时及是否耗尽单池扫描预算。

成功领取指事务提交并安排投递，兼有已有占位的重派。日志仅使用身份、数量、耗时和异常类型。单条领取详情使用 DEBUG。

参考 [新版部署说明](../../deployment/cron_phase2_deployment.md) 的模型池轮询与预算约定。

- [x] 在 `tests/unit/scheduler/test_managed_cron_pool_fairness.py` 增加对分页、领取数和预算日志的断言，验证现有实现缺少所需日志。
- [x] 在 `scheduler/src/scheduler/app/services/cron/managed/recovery.py` 记录整轮、单池、找池、配额、候选查询和领取。用实际提交 SWE 投递的回调统计领取，原有检查计数继续供调用方使用。
- [x] 在 `scheduler/src/scheduler/app/services/cron/managed/dispatcher.py` 补充 SWE HTTP 往返与共库核对时间。
- [x] 用项目虚拟环境运行轮询公平性、父任务配额、派发器与既有日志测试。90 项通过，中文注释检查在基线复现后单独排除。Black 和 `git diff --check` 通过。
