import { useEffect, useRef, useState } from "react";
import { Alert, Button, Checkbox, Input, Spin, Table, Tag } from "antd";
import {
  CalendarDays,
  ChevronRight,
  Database,
  Filter,
  MessagesSquare,
  RefreshCw,
} from "lucide-react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { request } from "../../api/request";
import { useIframeStore } from "../../stores/iframeStore";
import { useAgentStore } from "../../stores/agentStore";
import { DEFAULT_SOURCE_ID } from "../../constants/identity";
import ObservabilityNav from "./ObservabilityNav";
import styles from "./index.module.less";

type SessionItem = {
  chat_id: string;
  session_id: string;
  title: string;
  tenant_id: string;
  agent_id: string;
  source_id: string;
  updated_at: string;
  status: string;
  observation_status?: "available" | "absent" | "unknown";
};
type SessionList = {
  items: SessionItem[];
  next_cursor: string | null;
  history_total: number | null;
};
const date = (v: string | null) => (v ? new Date(v).toLocaleString() : "—");
const sessionKey = (item: SessionItem) =>
  JSON.stringify([item.tenant_id, item.agent_id, item.chat_id]);

const timelineUrl = (
  item: SessionItem,
  embedded: string,
  listSearch: string,
) => {
  const query = new URLSearchParams(embedded);
  if (listSearch) query.set("list_search", listSearch);
  query.set("list_focus", sessionKey(item));
  if (item.tenant_id) query.set("tenant_id", item.tenant_id);
  if (item.agent_id) query.set("agent_id", item.agent_id);
  return `/agent-observability/sessions/${encodeURIComponent(
    item.chat_id,
  )}?${query}`;
};

export default function Sessions() {
  const source = useIframeStore((s) => s.source);
  const userId = useIframeStore((s) => s.userId);
  const manager = useIframeStore((s) => s.manager);
  const admin = useIframeStore((s) => s.isSuperManager);
  const selectedAgent = useAgentStore((s) => s.selectedAgent);
  const allowed = manager || admin;
  const scopeKey = JSON.stringify([
    source,
    userId,
    manager,
    admin,
    selectedAgent,
  ]);
  const location = useLocation();
  const navigate = useNavigate();
  const previousScope = useRef(scopeKey);
  const scopeChanged = previousScope.current !== scopeKey;
  useEffect(() => {
    if (!scopeChanged) return;
    previousScope.current = scopeKey;
    const params = new URLSearchParams(location.search);
    params.delete("cursor");
    params.delete("previous");
    navigate({ search: params.toString() }, { replace: true });
  }, [location.search, navigate, scopeChanged, scopeKey]);
  if (scopeChanged) return null;
  return (
    <SessionListView
      key={scopeKey}
      allowed={allowed}
      source={source || DEFAULT_SOURCE_ID}
    />
  );
}

function SessionListView({
  allowed,
  source,
}: {
  allowed: boolean;
  source: string;
}) {
  const location = useLocation();
  const navigate = useNavigate();
  const params = new URLSearchParams(location.search);
  const embedded = params.get("hideMenu") === "true" ? "?hideMenu=true" : "";
  const [draft, setDraft] = useState(params.get("session_id") || "");
  const toLocal = (value: string) => {
    if (!value) return "";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return "";
    return new Date(date.getTime() - date.getTimezoneOffset() * 60000)
      .toISOString()
      .slice(0, 16);
  };
  const [tenant, setTenant] = useState(params.get("tenant_id") || "");
  const [agent, setAgent] = useState(params.get("agent_id") || "");
  const [title, setTitle] = useState(params.get("title") || "");
  const [start, setStart] = useState(toLocal(params.get("updated_from") || ""));
  const [end, setEnd] = useState(toLocal(params.get("updated_to") || ""));
  const [list, setList] = useState<SessionList | null>(null);
  const [error, setError] = useState<
    "invalid" | "forbidden" | "unavailable" | null
  >(null);
  const [retry, setRetry] = useState(0);
  const sessionId = params.get("session_id") || "";
  const cursor = params.get("cursor") || "";
  const onlyObserved = params.get("only_observed") === "true";
  const [openedAt] = useState(() => new Date().toISOString());
  const recentAt = params.get("recent_at") || openedAt;
  const customTime = params.has("updated_from") || params.has("updated_to");
  const filterSearch = location.search;
  const listParams = new URLSearchParams(filterSearch);
  if (!customTime) listParams.set("recent_at", recentAt);
  const listSearch = `?${listParams}`;
  const focusedSession = (location.state as { sessionFocus?: string } | null)
    ?.sessionFocus;
  const tableContainer = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!list || !focusedSession) return;
    const rows =
      tableContainer.current?.querySelectorAll<HTMLElement>("[data-row-key]");
    const row = Array.from(rows || []).find(
      (item) => item.dataset.rowKey === focusedSession,
    );
    row?.scrollIntoView?.({ block: "nearest" });
    row?.focus({ preventScroll: true });
  }, [focusedSession, list]);
  const appliedTenant = params.get("tenant_id") || "";
  const appliedAgent = params.get("agent_id") || "";
  const appliedTitle = params.get("title") || "";
  const appliedStart = params.get("updated_from") || "";
  const appliedEnd = params.get("updated_to") || "";
  useEffect(() => {
    setDraft(sessionId);
    setTenant(appliedTenant);
    setAgent(appliedAgent);
    setTitle(appliedTitle);
    setStart(toLocal(appliedStart));
    setEnd(toLocal(appliedEnd));
  }, [
    sessionId,
    appliedTenant,
    appliedAgent,
    appliedTitle,
    appliedStart,
    appliedEnd,
  ]);
  useEffect(() => {
    if (!allowed) return;
    let active = true;
    setList(null);
    setError(null);
    const query = new URLSearchParams({ limit: "50" });
    const activeParams = new URLSearchParams(filterSearch);
    for (const key of [
      "session_id",
      "tenant_id",
      "agent_id",
      "title",
      "updated_from",
      "updated_to",
      "only_observed",
    ]) {
      const value = activeParams.get(key);
      if (value) query.set(key, value);
    }
    if (!customTime) {
      const endTime = Date.parse(recentAt);
      const end = Number.isFinite(endTime) ? endTime : Date.parse(openedAt);
      query.set(
        "updated_from",
        new Date(end - 24 * 60 * 60 * 1000).toISOString(),
      );
      query.set("updated_to", new Date(end).toISOString());
    }
    if (cursor) query.set("cursor", cursor);
    request<SessionList>(`/agent-observability/sessions?${query}`)
      .then((value) => {
        if (!active) return;
        if (
          sessionId &&
          !(location.state as { preventAutoOpen?: boolean } | null)
            ?.preventAutoOpen &&
          value.items.length === 1 &&
          !value.next_cursor &&
          !cursor
        ) {
          navigate(timelineUrl(value.items[0], embedded, listSearch), {
            replace: true,
          });
          return;
        }
        setList(value);
      })
      .catch((e: Error & { status?: number }) => {
        if (!active) return;
        setError(
          e.status === 400 || e.status === 422
            ? "invalid"
            : e.status === 403
            ? "forbidden"
            : "unavailable",
        );
      });
    return () => {
      active = false;
    };
  }, [
    allowed,
    cursor,
    embedded,
    navigate,
    retry,
    sessionId,
    filterSearch,
    listSearch,
    customTime,
    openedAt,
    recentAt,
    location.state,
  ]);
  const updateQuery = (next: URLSearchParams) =>
    navigate({
      pathname: "/agent-observability/sessions",
      search: next.toString(),
    });
  const submit = (event: React.FormEvent) => {
    event.preventDefault();
    const next = new URLSearchParams(embedded);
    if (draft.trim()) next.set("session_id", draft.trim());
    if (tenant.trim()) next.set("tenant_id", tenant.trim());
    if (agent.trim()) next.set("agent_id", agent.trim());
    if (title.trim()) next.set("title", title.trim());
    if (start) next.set("updated_from", new Date(start).toISOString());
    if (end) next.set("updated_to", new Date(end).toISOString());
    if (!start && !end) next.set("recent_at", new Date().toISOString());
    if (onlyObserved) next.set("only_observed", "true");
    updateQuery(next);
  };
  const clearFilters = () => {
    // URL 可能本来就没有 session_id，必须同时清空输入框草稿。
    setDraft("");
    setTenant("");
    setAgent("");
    setTitle("");
    setStart("");
    setEnd("");
    const next = new URLSearchParams(embedded);
    next.set("recent_at", new Date().toISOString());
    updateQuery(next);
  };
  if (!allowed)
    return (
      <main className={styles.page}>
        <Alert type="warning" message="无权访问智能体观测" />
      </main>
    );
  return (
    <main className={styles.page}>
      <ObservabilityNav embedded={embedded} source={source} />
      <div className={styles.sectionHead}>
        <div>
          <h1>会话列表</h1>
          <p className={styles.subtitle}>按租户与更新时间查找会话</p>
        </div>
        <Button
          icon={<RefreshCw size={14} />}
          onClick={() => {
            if (!customTime && !cursor) {
              const next = new URLSearchParams(filterSearch);
              next.set("recent_at", new Date().toISOString());
              updateQuery(next);
            } else {
              setRetry((n) => n + 1);
            }
          }}
        >
          刷新
        </Button>
      </div>
      <div className={styles.scopeBar} aria-label="当前查询范围">
        <Database size={15} aria-hidden="true" />
        <strong>当前范围</strong>
        <span>Source：{source}</span>
        <span>租户：{appliedTenant || "全部租户"}</span>
        <span>
          <CalendarDays size={14} aria-hidden="true" />
          {customTime
            ? `${date(appliedStart)} 至 ${date(appliedEnd)}`
            : "最近 24 小时"}
        </span>
      </div>
      <section
        className={`${styles.resultsPanel} ${styles.sessionFilters}`}
        aria-label="会话查询"
      >
        <form className={styles.filters} onSubmit={submit}>
          <h2 className={styles.filterHeading}>
            <Filter size={16} aria-hidden="true" />
            筛选条件
          </h2>
          <label>
            租户 ID
            <Input
              value={tenant}
              onChange={(event) => setTenant(event.target.value)}
              placeholder="留空查看全部租户"
            />
          </label>
          <label>
            会话更新时间起
            <Input
              type="datetime-local"
              aria-label="会话更新时间起"
              value={start}
              onChange={(e) => setStart(e.target.value)}
            />
          </label>
          <label>
            会话更新时间止
            <Input
              type="datetime-local"
              aria-label="会话更新时间止"
              value={end}
              onChange={(e) => setEnd(e.target.value)}
            />
          </label>
          <div className={styles.actions}>
            <Button type="primary" htmlType="submit">
              查找
            </Button>
            <Button onClick={clearFilters}>重置</Button>
          </div>
          <details
            className={styles.moreFilters}
            open={
              Boolean(
                sessionId || appliedAgent || appliedTitle || onlyObserved,
              ) || undefined
            }
          >
            <summary>
              更多筛选
              {(sessionId || appliedAgent || appliedTitle || onlyObserved) &&
                " · 已启用"}
            </summary>
            <div className={styles.advancedFields}>
              <label>
                会话 ID
                <Input
                  aria-label="会话 ID"
                  value={draft}
                  onChange={(e) => setDraft(e.target.value)}
                  placeholder="完整 Session ID"
                />
              </label>
              <label>
                Agent
                <Input
                  aria-label="Agent"
                  value={agent}
                  onChange={(e) => setAgent(e.target.value)}
                />
              </label>
              <label>
                标题
                <Input
                  aria-label="标题"
                  value={title}
                  onChange={(e) => setTitle(e.target.value)}
                />
              </label>
              <Checkbox
                checked={onlyObserved}
                onChange={(event) => {
                  const next = new URLSearchParams(listSearch);
                  if (event.target.checked) next.set("only_observed", "true");
                  else next.delete("only_observed");
                  next.delete("cursor");
                  next.delete("previous");
                  updateQuery(next);
                }}
              >
                仅看有观测记录
              </Checkbox>
            </div>
          </details>
        </form>
      </section>
      <section className={styles.resultsPanel} aria-label="会话列表结果">
        <div className={styles.tableBar}>
          <strong>
            {list?.history_total != null
              ? `${list.history_total} 个会话`
              : "会话"}
          </strong>
          <span>{appliedTenant || "全部租户"}</span>
          <span className={styles.resultHint}>最近更新时间倒序</span>
        </div>
        {error === "invalid" ? (
          <div className={styles.state}>
            <p>请求参数无效</p>
            <Button onClick={clearFilters}>清除筛选</Button>
          </div>
        ) : error === "forbidden" ? (
          <div className={styles.state}>
            <p>无权访问可观测数据</p>
          </div>
        ) : error === "unavailable" ? (
          <div className={styles.state}>
            <p>
              {onlyObserved ? "观测筛选暂不可用" : "会话存储或查询暂不可用"}
            </p>
            <Button onClick={() => setRetry((n) => n + 1)}>重试</Button>
          </div>
        ) : !list ? (
          <div className={styles.state}>
            <Spin tip="正在加载" />
          </div>
        ) : (
          <>
            <div ref={tableContainer}>
              <Table<SessionItem>
                rowKey={sessionKey}
                dataSource={list.items}
                pagination={false}
                scroll={{ x: 760 }}
                onRow={(item) => ({
                  tabIndex: 0,
                  "aria-label": `打开会话 ${item.chat_id}`,
                  className: styles.runRow,
                  onClick: () =>
                    navigate(timelineUrl(item, embedded, listSearch)),
                  onKeyDown: (event) => {
                    if (event.target !== event.currentTarget) return;
                    if (event.key === "Enter" || event.key === " ") {
                      event.preventDefault();
                      navigate(timelineUrl(item, embedded, listSearch));
                    }
                  },
                })}
                locale={{
                  emptyText: (
                    <span>
                      {onlyObserved && list.next_cursor
                        ? "本页暂无匹配，可继续查找"
                        : "没有可查看的会话"}{" "}
                      {(sessionId ||
                        params.has("tenant_id") ||
                        params.has("agent_id") ||
                        params.has("title") ||
                        params.has("updated_from") ||
                        params.has("updated_to")) && (
                        <Button onClick={clearFilters}>清除筛选</Button>
                      )}
                    </span>
                  ),
                }}
                columns={[
                  {
                    title: "会话 / Session ID",
                    render: (_, item) => (
                      <div className={styles.sessionIdentity}>
                        <MessagesSquare size={16} aria-hidden="true" />
                        <div>
                          <Link
                            to={timelineUrl(item, embedded, listSearch)}
                            onClick={(event) => event.stopPropagation()}
                          >
                            {item.title || "未命名会话"}
                          </Link>
                          <span className={styles.mono} title={item.session_id}>
                            {item.session_id}
                          </span>
                        </div>
                      </div>
                    ),
                  },
                  {
                    title: "租户",
                    dataIndex: "tenant_id",
                    width: 145,
                    ellipsis: true,
                  },
                  {
                    title: "Agent",
                    dataIndex: "agent_id",
                    width: 140,
                    ellipsis: true,
                  },
                  {
                    title: "最近更新",
                    width: 175,
                    render: (_, item) => date(item.updated_at),
                  },
                  {
                    title: "观测记录",
                    render: (_, item) => (
                      <Tag
                        color={
                          item.observation_status === "available"
                            ? "success"
                            : "default"
                        }
                      >
                        {
                          {
                            available: "有观测记录",
                            absent: "暂无观测记录",
                            unknown: "观测状态未知",
                          }[item.observation_status || "unknown"]
                        }
                      </Tag>
                    ),
                  },
                  {
                    key: "open",
                    width: 42,
                    render: () => (
                      <ChevronRight
                        size={16}
                        aria-hidden="true"
                        className={styles.muted}
                      />
                    ),
                  },
                ]}
              />
            </div>
            <div className={styles.pagination}>
              <span>
                本页 {list.items.length} 条
                {list.history_total != null &&
                  ` · 共 ${list.history_total} 个会话`}
              </span>
              <Button
                disabled={!params.has("previous")}
                onClick={() => {
                  const next = new URLSearchParams(listSearch);
                  const previous = next.getAll("previous");
                  const cursor = previous.pop();
                  next.delete("previous");
                  previous.forEach((v) => next.append("previous", v));
                  if (cursor) next.set("cursor", cursor);
                  else next.delete("cursor");
                  updateQuery(next);
                }}
              >
                上一页
              </Button>
              <Button
                disabled={!list.next_cursor}
                onClick={() => {
                  const next = new URLSearchParams(listSearch);
                  next.append("previous", next.get("cursor") || "");
                  next.set("cursor", list.next_cursor || "");
                  updateQuery(next);
                }}
              >
                {onlyObserved && list.next_cursor && list.items.length < 50
                  ? "继续查找"
                  : "下一页"}
              </Button>
            </div>
          </>
        )}
      </section>
    </main>
  );
}
