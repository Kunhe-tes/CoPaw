# 故障阶段判别

先判断故障在哪个阶段，再沿当前入口查证。下列分类是定位方法，不预设具体根因。

## 先判断故障阶段

- **请求未进入执行**：检查认证、路由、scope 解析和准入结果。
- **已接纳但无终态**：检查执行 owner、取消/超时、后台任务及状态结算。
- **执行有结果但未持久化**：检查写入确认、事务、幂等键和失败后的重试。
- **存储有结果但页面缺失**：检查查询 scope、分页/归档、投影和前端状态更新。
- **日志与用户现象不一致**：用同一请求的 trace/run/session/turn 标识关联各阶段，确认日志是否来自同一 Pod 和时间窗口。

## UniAgent 训练回合的模型路由

- 出现 `CoPaw provider '…' changed during the episode` 时，先核对实际加载的 UniAgent runner。旧实现会临时改写共享 Provider，结束时发现当前地址既非原地址也非本次 Gateway 地址就会报错。多副本的缓存不一致、单副本的重叠回合或其他配置写入均可能触发。仅凭这条异常无法判断是哪一种。
- 按 Gateway session ID 对照 CoPaw 请求和轨迹。新 runner 只发一次 `POST /api/agent/process`，由 `channel_meta.model_override` 携带当前租户和来源下的 `provider_id`、`model` 和本次 `base_url`。若仍出现模型管理写请求，先排除旧进程。若 SSE 成功却没有轨迹，确认每个副本都支持该字段，并检查主 Agent 的模型请求是否进入对应的 `/sessions/<sid>/v1/chat/completions`。
- 用带唯一标记的测试题核对 Gateway 用户消息、生成 token 和对应奖励。检查同一 Agent 的 `running.llm_chat_max_concurrent` 和来源限流配置，区分模型请求排队与路由错误。请求覆盖不改变 Provider 和租户默认模型，无需在回合结束后回写地址。

## 更新

只有当某类故障反复出现且需要不同的判别流程时，才增加专项方法。记录流程和证伪条件，不记录某一次的根因叙述。
