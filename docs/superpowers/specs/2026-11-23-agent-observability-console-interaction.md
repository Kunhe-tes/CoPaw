# Swe Agent 可观测页面交互设计

> **历史设计稿**：其中 inbox/projector、NAS 正文和旧表结构已被 `.scratch/agent-observability-storage-redesign/spec.md` 取代。当前字段与存储合同以 [事件契约](../../agent-observability-events.md)、[四表 DDL](../../../scripts/sql/agent_observability_schema.sql) 和 [部署手册](../../deployment/agent-observability-production.md) 为准。

交互参考 [Trace 视图设计方案](../../Agent_Observability_Trace_视图设计方案.md) 和 [HTML demo](../../agent-trace-preview.html)。领域模型沿用 [独立 Agent 可观测设计](2026-11-15-independent-agent-observability-design.md#101-runattempt-与视图中的-trace)。下文的接口以 [实际路由](../../../src/swe/observability/query.py) 为准，字段以 [SQL 查询](../../../src/swe/observability/store.py) 和 [五表 DDL](../../../.scratch/agent-observability/schema-draft.sql) 为准。

## 页面入口与返回

Console 独立入口「Agent 可观测」进入 `/agent-observability/runs`。点击 Run 行进入 `/agent-observability/runs/{run_id}`。详情支持 `?attempt={attempt_id}&span={span_id}`，显式链接优先恢复对应 Attempt 和 Span。筛选写入列表 URL，返回时恢复列表游标、滚动和原行焦点。详情中的 Attempt 和 Span 选中状态可复制链接。嵌入时保留 `hideMenu=true`。

**已确认**　manager 和 admin 均在当前 Source 内完成从执行列表到正文证据的排查。页面展示当前 Source，后端根据请求上下文解析 Source 和有效租户。列表与性能查询使用 API 默认范围，由服务端取当前 Source。

Run 深链接返回 404 时显示「当前范围内找不到此执行记录」，并提供返回执行记录的入口。Run 可读而目标 Attempt 或 Span 不可用时保留 Run 摘要，显示定位失败，并提供回到最近一次 Attempt 的操作。当前工作上下文变化后重新查询，并清除旧上下文的游标、详情、正文和迟到响应。

~~~mermaid
flowchart LR
    L["执行记录"] --> R["Run 状态与摘要"]
    R --> A["最近一次 Attempt"]
    R --> E["定位异常"]
    E --> T["对应 Attempt 的树与瀑布图"]
    A --> T
    T --> S["Span 详情"]
    S --> V["正文证据 · 事件与关联 · 资产"]
~~~

## 执行记录

- 默认最近 24 小时，按开始时间倒序，每页 50 条，通过 `next_cursor` 加载下一页。切换筛选或排序时重新从第一页查询。页脚显示当前加载条数和翻页入口。
- 标识查询先选择 Run ID、Attempt ID 或 Session ID，再输入完整值。精确 ID 可查历史记录。普通筛选包括时间范围、Agent ID、Run 状态、最短已知耗时。支持开始时间和耗时倒序，耗时排序仅展示已结束且耗时已知的 Run。
- 每行一个 Run，展示开始时间、Agent、Run 状态、耗时、LLM/Tool 次数、Tokens 和 Run ID。已知的零用量显示为 0，未知值显示「—」。仅在输入和输出均已知时显示合计。数据质量用独立标记呈现。成本留给具备价格和用量口径的后续版本。
- 查询为空时可清除筛选或更换时间窗。候选超限提示缩小时间范围或使用精确 ID。采集关闭时照常查询已有记录。存储不可用时显示失败和重试入口。

## Run 详情

**已确认**　从列表打开时，顶部展示 Run 最终状态，尚未结束时展示当前状态。执行区默认打开最近一次已观测的 Attempt，按 `attempt_index` 确定。顶部保留 Run 状态、耗时、调用与用量摘要，切换 Attempt 只更新下方执行区。无 Attempt 时保留 Run 摘要，并显示「尚无已观测的执行片段」。

Attempt 导航按执行顺序展示序号、状态和时间区间。审批等待显示为 Run 状态或 Attempt 间的已观测事实。新的 Attempt 到达时提示「有新的 Attempt」，允许用户在当前位置读完。后台 SubAgent 使用其可见的独立状态和时长，允许同屏展示「Run 已成功」和「后台任务运行中」。

顶部「定位异常」跨当前 Run 检索异常 Span，按开始时间和 Span ID 返回可定位的结果。点击结果后切换到对应 Attempt、展开可用祖先，并滚动到目标行。右侧面板随选中行更新。异常是检索入口，Run 结论仍取自 Run 状态字段。

### 执行树与瀑布图

- 左侧树和中间时间轴共用行顺序、滚动及选中状态。使用 `parent_span_id` 构建所选 Attempt 的真实层级，同级按开始时间和 Span ID 排序。时间轴以 Attempt 起点为原点，并容纳可见后台操作的结束时间。开始和结束都已知时绘制区间，缺结束时间时根据状态和质量显示「进行中」或「结束时间未知」。并行操作保留重叠时间条。
- 有更多 Span 时显示「加载更多」。祖先尚未加载、服务端确认父节点缺失、祖先查询达到深度限制分别提示。搜索以当前 Attempt 为范围，由服务端查找名称、操作、工具和模型字段，点击命中可跨分页定位。展开父级时保留原选中项。
- 首次打开 Attempt 时右侧展示 Attempt 概览，用户点选或通过深链接恢复 Span 后切换为节点详情。支持行及时间条点击、上下键移动焦点、回车选择，以及树节点展开和收起。
- 手动刷新重读已加载分页并按 Span ID 去重，以纳入落在旧页前方的晚到节点。保留仍有效的选中、展开和滚动位置。活动 Run 或已知后台执行采用 5 秒有界轮询，页面隐藏时暂停，已知执行均终止后保留手动刷新。刷新时间与投影时间分别显示。

### 节点详情

| 页签 | 内容与行为 |
|---|---|
| 概览 | 操作、标识、时间、状态、质量和受控错误字段。LLM 按可用值展示请求模型、实际模型、用量、首有效 chunk 或首可见文本耗时。Tool 和 SubAgent 展示各自已观测的标识与执行状态 |
| 正文证据 | 主动打开页签后按所选 Span 请求。显示留存片段及可用、待写入、未留存、已压缩或不可用等状态。分段正文通过「继续加载」展示 |
| 事件与关联 | 按服务端事件顺序与游标展示。可解析且有权访问的关联可跳转，其他关联展示摘要 |
| 资产 | 展示关联资产及来源，按接口游标继续读取 |

窄容器下将节点详情收进抽屉，关闭后焦点回到原 Span 行。树和时间轴在同一可横向滚动的区域。桌面 Shell、1280/1440 宽度和嵌入模式按 [Console 设计规范](../../../console/DESIGN.md#verification) 验收。

## 统计与数据契约

执行列表保持为首屏。可折叠总览沿用当前 Source 和时间范围，展示业务 Turn、已观测 Run、后台 SubAgent 以及性能样本。各项标明数据来源、样本量和统计时间，百分位和失败率使用接口返回口径。业务总体不可用或性能样本为空时各自展示状态。

| 交互 | 已实现的 API，统一前缀为 `/agent-observability` | 数据来源 |
|---|---|---|
| 采集与存储提示 | `GET /capabilities`，管理员可查 `GET /health` | 采集与投影运行时、独立存储就绪状态 |
| 查找执行记录 | `GET /runs` | `swe_agentobs_runs`，Attempt ID 筛选关联 `swe_agentobs_attempts` |
| Run 摘要、Attempt 切换和树分页 | `GET /runs/{run_id}`，传 `attempt_id`、`span_cursor` | `swe_agentobs_runs`、`swe_agentobs_attempts`、`swe_agentobs_spans` |
| 搜索、定位异常、深链接和祖先 | `GET /runs/{run_id}/spans/search`、`GET /runs/{run_id}/spans/{span_id}/ancestors` | `swe_agentobs_spans` |
| 事件、关联和资产 | `GET /runs/{run_id}/events`，以 `view=links` 查询关联；`GET /runs/{run_id}/assets` | `swe_agentobs_events` 和相关投影 |
| 正文证据 | `GET /runs/{run_id}/spans/{span_id}/evidence` | 观测证据引用和授权会话存储中的 NAS 正文 |
| 业务与性能总览 | `GET /business-population`、`GET /performance` | 现有业务存储与独立 Run/Span 投影，按响应的 `population_source` 展示 |

`swe_agentobs_inbox` 是元数据入库与投影的中间层，页面从独立查询接口读取投影。Run 详情当前按一次响应返回 Attempt 集合，Span 默认 200 行、最多 500 行。单 Span 的深链接通过祖先接口读取目标及路径。

## 验收场景

1. Attempt 1 工具异常后进入审批，Attempt 2 成功结束。默认展示 Run 成功和 Attempt 2，用户点「定位异常」后可回到 Attempt 1 的工具节点。
2. 审批仍待处理，或 Run 已终态而已知后台操作还在运行。顶部与执行区分别展示各自状态。
3. 搜索命中位于未加载页，父节点可查询或已确认缺失。能定位并正确显示父级状态；刷新补到的 Span 或祖先后保留原位置。
4. 采集关闭但已有历史记录，存储暂不可用，正文未留存或不可用，以及两种统计来源的可用性不同。分别检验页面文案和恢复操作。
5. 在当前浏览器和 Chromium 108 或对应 360 内核中验证 1280/1440 宽度、`hideMenu=true`、键盘操作与长列表滚动。
6. manager 与 admin 都能在当前 Source 内从列表进入 Run、定位 Span 并读取有权限的正文。使用 Source A 的上下文打开 Source B 的 Run 链接时展示统一的未找到状态。切换上下文后验证旧分页和证据响应已清除。
