# 定时批量刷新 cron token

调度器每轮直连 SWE 应用，发送一次
`POST /api/internal/cron/auth/refresh-tokens`。无需登录、内部鉴权或身份请求头。
请求体需要指定筛选窗口和签发速率：

```json
{
  "expires_within_minutes": 60,
  "qps": 2
}
```

`expires_within_minutes` 为 0–10080 的分钟数。接口筛选没有 token、没有到期时间，
或 token 到期时间早于当前 UTC 时间加该窗口的记录；超出窗口的有效 token 不会读取完整行或签发。
`qps` 是 0.1–10 的每秒签发上限。签发调用之间至少间隔 `1 / qps` 秒；
筛选和数据库读取不计入该速率。

本机可直接访问，例如：

```sh
curl -X POST http://127.0.0.1:8088/api/internal/cron/auth/refresh-tokens \
  -H 'Content-Type: application/json' \
  -d '{"expires_within_minutes":60,"qps":2}'
```

端口替换为实际应用端口。调度器在其他主机时，将实际连接来源 IP 加入
`SWE_CRON_AUTH_REFRESH_ALLOWED_IPS`（逗号分隔、仅精确地址）。
接口仅供内网直连；不要通过公网网关或反向代理转发此路径，
即使该代理不会添加转发头。应用会拒绝带浏览器 Origin 或常见代理转发头的请求。

`202 {"status":"accepted"}` 表示当前进程已接收，最终结果以 SWE 日志为准。
同进程任务仍在执行时返回 `409`。多实例共用同一 MySQL 主库时，由 MySQL 命名锁
保证同时只有一轮；未取得锁的实例会记录 `outcome=already_running`。

任务按 `swe_cron_auth_states.storage_scope_id` 逐页扫描主键，再按原始主键读取
当时的完整记录。跳过缺失或已过期的 `user_info`，其余符合 token 过期窗口的记录重新签发，
不复用旧 token。签发成功且数据库记录未被并发修改时，
按 UTC 写入新 token、到期时间和 Cookie。原有单条刷新接口保持原判定规则。
单条接口仅在 auth token 剩余有效期超过 10 分钟时复用缓存。
批量接口日志中的“cache hit”表示符合过期窗口的记录含有有效 user_info；
“cache miss”表示该记录的 user_info 缺失或已过期。缓存命中后仍会按 qps 上限重新签发 auth token。

日志包含 `outcome`、`scanned`、`refreshed`、`skipped`、`conflicted`、
`failed` 和 `duration_ms`。任务在应用进程内运行，无持久队列或自动补跑；
进程退出时结束扫描，等待正在进行的签发退出后释放锁。生产签发实现应设置网络超时。
