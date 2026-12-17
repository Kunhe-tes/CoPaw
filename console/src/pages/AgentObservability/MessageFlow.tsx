import { useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Button, Spin } from "antd";
import {
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  CircleAlert,
  ClipboardCheck,
  Clock3,
  Copy,
  ExternalLink,
  Maximize2,
  Minimize2,
  MessagesSquare,
  ShieldAlert,
  Sparkles,
  Wrench,
} from "lucide-react";
import { Link, useLocation } from "react-router-dom";
import { request } from "../../api/request";
import { Markdown } from "@/components/agentscope-chat";
import { copyToClipboard } from "@/utils/clipboard";
import {
  aggregateMessageFlow,
  mergeEventPages,
  type FlowEvent,
  type FlowSpan,
  type MessageFlowStep,
} from "./messageFlowSteps";
import StepDetails from "./StepDetails";
import JevDecisionDetails from "./JevDecisionDetails";
import {
  jevStageLabel,
  jevStatusLabel,
  type ObservedJevDecision,
} from "./jevDecision";
import styles from "./messageFlow.module.less";

type ConversationMessage = {
  message_id?: string | null;
  occurrence_id?: number | null;
  span_id?: string | null;
  evidence_ref?: string | null;
  role?: "user" | "assistant" | string;
  occurred_at?: string | null;
  status?: string;
  message?: Record<string, unknown> | null;
  message_chunk?: string;
  chunk_offset?: number;
  chunk_encoding?: string;
  evidence_cursor?: string | null;
  has_more?: boolean;
  truncated?: boolean;
  pageCursor?: string | null;
  chunks?: string[];
};
type ConversationPage = {
  scope: "run" | "attempt";
  attempt_id: string | null;
  question: ConversationMessage;
  answers: ConversationMessage[];
  next_cursor: string | null;
};
type EventPage = { items: FlowEvent[]; next_cursor: string | null };
type AttemptStatus = string | null;

const statusLabels: Record<string, string> = {
  running: "进行中",
  accepted: "已接收",
  waiting_approval: "等待审批",
  succeeded: "已完成",
  completed: "已完成",
  failed: "失败",
  cancelled: "已停止",
  timed_out: "已超时",
  rejected: "已拒绝",
};
const evidenceStatusLabels: Record<string, string> = {
  available: "正文已记录",
  compacted: "正文已压缩",
  pending: "正文写入中",
  not_recorded: "正文未记录",
  not_saved: "正文未留存",
  truncated: "正文较长，继续读取可查看剩余内容",
  unresolved: "无法确认正文归属",
  unavailable: "正文暂不可用",
  already_returned: "原问题已在前页显示",
};

function record(value: unknown): value is Record<string, unknown> {
  return Boolean(value && typeof value === "object" && !Array.isArray(value));
}

function messageContent(item: ConversationMessage) {
  const content = item.message?.content;
  if (typeof content === "string") return content;
  if (Array.isArray(content)) {
    return content
      .map((block) => {
        if (typeof block === "string") return block;
        if (record(block) && typeof block.text === "string") return block.text;
        if (
          record(block) &&
          ["image", "image_url"].includes(String(block.type))
        ) {
          const url =
            typeof block.url === "string"
              ? block.url
              : record(block.image_url) &&
                typeof block.image_url.url === "string"
              ? block.image_url.url
              : typeof block.image_url === "string"
              ? block.image_url
              : "";
          return url && !url.startsWith("data:") ? `![附件](${url})` : "";
        }
        if (
          record(block) &&
          ["audio", "video", "file"].includes(String(block.type))
        ) {
          const url = [
            block.url,
            block.audio_url,
            block.video_url,
            block.file_url,
            block.file_id,
          ].find((candidate) => typeof candidate === "string" && candidate);
          const label =
            typeof block.filename === "string"
              ? block.filename
              : typeof block.file_name === "string"
              ? block.file_name
              : block.type === "audio"
              ? "音频附件"
              : block.type === "video"
              ? "视频附件"
              : "文件附件";
          return typeof url === "string" && !url.startsWith("data:")
            ? `[${label}](${url})`
            : `[${label}]`;
        }
        return "";
      })
      .filter(Boolean)
      .join("\n\n");
  }
  if (record(content) && typeof content.text === "string") return content.text;
  return "";
}

function messageTime(item: ConversationMessage) {
  const timestamp = item.message?.timestamp;
  return typeof timestamp === "string" ? timestamp : item.occurred_at || null;
}

function decodeBase64Url(value: string) {
  const normalized = value.replace(/-/g, "+").replace(/_/g, "/");
  const binary = window.atob(
    normalized + "=".repeat((4 - (normalized.length % 4)) % 4),
  );
  const bytes = new Uint8Array(binary.length);
  for (let index = 0; index < binary.length; index += 1) {
    bytes[index] = binary.charCodeAt(index);
  }
  return bytes;
}

function joinEvidenceChunks(chunks: string[]) {
  const pieces = chunks.map(decodeBase64Url);
  const length = pieces.reduce((total, piece) => total + piece.length, 0);
  const bytes = new Uint8Array(length);
  let offset = 0;
  pieces.forEach((piece) => {
    bytes.set(piece, offset);
    offset += piece.length;
  });
  return JSON.parse(new TextDecoder().decode(bytes)) as Record<string, unknown>;
}

function statusLabel(value?: string | null) {
  return value ? statusLabels[value] || value : "状态未记录";
}

function evidenceLabel(
  message: ConversationMessage,
  role: "user" | "assistant",
) {
  if (message.status === "available" || message.status === "compacted") {
    return message.status === "compacted"
      ? "正文已压缩"
      : "正文已记录，但没有可显示的文本";
  }
  if (message.has_more) return "正文较长，继续读取可查看剩余内容";
  if (message.status && evidenceStatusLabels[message.status]) {
    const label = evidenceStatusLabels[message.status];
    if (message.status === "not_recorded")
      return role === "user" ? "问题未记录" : "回复未记录";
    return label;
  }
  return role === "user" ? "问题未记录" : "回复未记录";
}

function stepName(step: MessageFlowStep, index: number) {
  const span = step.primarySpan;
  if (step.kind === "guard") {
    return jevStageLabel(
      (span?.jev as ObservedJevDecision | undefined)?.stage ||
        String(span?.operation || "").replace(/^jev\./, "") ||
        undefined,
    );
  }
  if (step.kind === "approval") return "工具审批";
  if (step.kind === "exception") return span?.name || "异常事件";
  if (step.kind === "subagent") {
    return String(
      span?.subagent?.business_subagent_key || span?.name || "后台任务",
    );
  }
  if (step.kind === "tool")
    return String(span?.tool_key || span?.name || "工具调用");
  if (span?.name && span.name !== "chat" && span.name !== "request_attempt") {
    return span.name;
  }
  return `模型调用 ${index + 1}`;
}

function stepLabel(step: MessageFlowStep) {
  if (step.kind === "model") return "模型调用";
  if (step.kind === "tool") return "工具调用";
  if (step.kind === "guard") return "Jev 判定";
  if (step.kind === "approval") return "审批";
  if (step.kind === "subagent") return "后台任务";
  return "异常";
}

function stepStatus(step: MessageFlowStep) {
  if (step.kind === "guard") {
    return jevStatusLabel(
      step.primarySpan?.jev as ObservedJevDecision | undefined,
      step.primarySpan?.status,
    );
  }
  if (step.kind === "approval") {
    const events = step.events;
    const latest = events[events.length - 1];
    return latest?.event_name === "approval.resolved"
      ? "已审批"
      : latest?.event_name === "approval.denied"
      ? "已拒绝"
      : "等待审批";
  }
  return statusLabel(
    step.primarySpan?.status || step.primarySpan?.technical_status,
  );
}

function stepDuration(step: MessageFlowStep) {
  const duration = step.primarySpan?.duration_us;
  return typeof duration === "number"
    ? `${(duration / 1_000_000).toFixed(2)} 秒`
    : "";
}

function isTerminal(status: AttemptStatus) {
  return Boolean(
    status && !["accepted", "running", "waiting_approval"].includes(status),
  );
}

function messageKey(message: ConversationMessage) {
  if (message.message_id && message.occurrence_id != null) {
    return `${message.message_id || ""}:${message.occurrence_id ?? ""}`;
  }
  return `evidence:${message.evidence_ref || ""}`;
}

function mergeAnswers(
  current: ConversationMessage[],
  incoming: ConversationMessage[],
  pageCursor: string | null,
) {
  const answers = new Map(current.map((item) => [messageKey(item), item]));
  incoming.forEach((item) => {
    const key = messageKey(item);
    const old = answers.get(key);
    answers.set(key, {
      ...old,
      ...item,
      pageCursor: item.pageCursor ?? pageCursor,
    });
  });
  return [...answers.values()].sort((left, right) => {
    const leftTime = Date.parse(messageTime(left) || "");
    const rightTime = Date.parse(messageTime(right) || "");
    return (
      (Number.isFinite(leftTime) ? leftTime : Number.POSITIVE_INFINITY) -
        (Number.isFinite(rightTime) ? rightTime : Number.POSITIVE_INFINITY) ||
      messageKey(left).localeCompare(messageKey(right))
    );
  });
}

export default function MessageFlow({
  runId,
  chatKey,
  rootQuestionKey,
  tenantKey,
  agentKey,
  attemptId,
  attemptStatus,
  durationUs,
  spans,
  events,
  sourceKey,
  refreshKey,
  toolbarHost,
  hasMoreSpans,
  loadingSpans,
  onLoadMoreSpans,
  onLocateException,
}: {
  runId: string;
  chatKey?: string | null;
  rootQuestionKey?: string | null;
  tenantKey?: string | null;
  agentKey?: string | null;
  attemptId: string;
  attemptStatus: string | null;
  durationUs: number | null;
  spans: FlowSpan[];
  events: FlowEvent[];
  sourceKey: string;
  refreshKey: number;
  toolbarHost?: HTMLElement | null;
  hasMoreSpans: boolean;
  loadingSpans: boolean;
  onLoadMoreSpans: () => void;
  onLocateException: (spanId: string) => void;
}) {
  const panel = useRef<HTMLElement>(null);
  const lastFocusedEntry = useRef<HTMLElement | null>(null);
  const hasLoadedConversation = useRef(false);
  const location = useLocation();
  const [question, setQuestion] = useState<ConversationMessage | null>(null);
  const [answers, setAnswers] = useState<ConversationMessage[]>([]);
  const [conversationCursor, setConversationCursor] = useState<string | null>(
    null,
  );
  const [conversationLoading, setConversationLoading] = useState(false);
  const [conversationError, setConversationError] = useState<
    "unavailable" | "forbidden" | null
  >(null);
  const [conversationRetry, setConversationRetry] = useState(0);
  const [eventCursor, setEventCursor] = useState<string | null>(null);
  const [eventsLoading, setEventsLoading] = useState(false);
  const [eventsError, setEventsError] = useState(false);
  const [eventRetry, setEventRetry] = useState(0);
  const [loadedEventPages, setLoadedEventPages] = useState<FlowEvent[]>([]);
  const [loadingAnswerKey, setLoadingAnswerKey] = useState<string | null>(null);
  const [answerChunkError, setAnswerChunkError] = useState<string | null>(null);
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  const [loadedDetails, setLoadedDetails] = useState<Record<string, boolean>>(
    {},
  );
  const [summaryExpanded, setSummaryExpanded] = useState<boolean | null>(null);
  const [fullscreen, setFullscreen] = useState(false);
  const [copyStatus, setCopyStatus] = useState("");
  const [loadMoreAnswers, setLoadMoreAnswers] = useState(false);

  useEffect(() => {
    let active = true;
    setConversationError(null);
    setConversationLoading(!hasLoadedConversation.current);
    const params = new URLSearchParams({ attempt_id: attemptId });
    request<ConversationPage>(
      `/agent-observability/runs/${encodeURIComponent(
        runId,
      )}/conversation?${params}`,
    )
      .then((page) => {
        if (!active) return;
        if (page.attempt_id !== attemptId) return;
        if (page.question?.status !== "already_returned") {
          setQuestion({
            ...page.question,
            chunks: page.question?.message_chunk
              ? [page.question.message_chunk]
              : [],
          });
        }
        setAnswers((current) =>
          mergeAnswers(
            current,
            (page.answers || []).map((item) => ({
              ...item,
              chunks: item.message_chunk ? [item.message_chunk] : [],
            })),
            null,
          ),
        );
        hasLoadedConversation.current = true;
        setConversationCursor((current) => current || page.next_cursor || null);
      })
      .catch((error: { status?: number }) => {
        if (active)
          setConversationError(
            error.status === 403 ? "forbidden" : "unavailable",
          );
      })
      .finally(() => {
        if (active) setConversationLoading(false);
      });
    return () => {
      active = false;
    };
  }, [runId, attemptId, sourceKey, refreshKey, conversationRetry]);

  useEffect(() => {
    let active = true;
    setEventsError(false);
    setEventsLoading(true);
    const params = new URLSearchParams({ limit: "100" });
    request<EventPage>(
      `/agent-observability/runs/${encodeURIComponent(runId)}/events?${params}`,
    )
      .then((page) => {
        if (!active) return;
        setEventCursor(page.next_cursor || null);
        // Keep pages merged by event ID. Aggregate scopes them to this Attempt.
        setLoadedEventPages((current) =>
          mergeEventPages(current, page.items || []),
        );
      })
      .catch(() => {
        if (active) setEventsError(true);
      })
      .finally(() => {
        if (active) setEventsLoading(false);
      });
    return () => {
      active = false;
    };
  }, [runId, attemptId, sourceKey, refreshKey, eventRetry]);

  const allEvents = useMemo(
    () => mergeEventPages(events, loadedEventPages),
    [events, loadedEventPages],
  );
  const steps = useMemo(
    () => aggregateMessageFlow(spans, allEvents, attemptId),
    [spans, allEvents, attemptId],
  );
  const expandStepsInitially =
    !isTerminal(attemptStatus) ||
    [
      "failed",
      "rejected",
      "cancelled",
      "timed_out",
      "waiting_approval",
    ].includes(String(attemptStatus)) ||
    steps.some((step) => step.attemptCount && step.attemptCount > 1) ||
    steps.length <= 5;
  const stepsExpanded = summaryExpanded ?? expandStepsInitially;
  const visibleAnswers = answers;
  const answersBySpan = useMemo(() => {
    const grouped = new Map<string, ConversationMessage[]>();
    visibleAnswers.forEach((answer) => {
      const spanId = answer.span_id;
      if (!spanId) return;
      const matchedIndex = steps.findIndex(
        (step) =>
          step.primarySpan?.span_id === spanId ||
          step.detailSpans.some((span) => span.span_id === spanId),
      );
      const matchedStep = steps[matchedIndex];
      const nextStep = steps[matchedIndex + 1];
      const answerAt = Date.parse(messageTime(answer) || "");
      const nextStepAt = Date.parse(nextStep?.at || "");
      if (
        !matchedStep ||
        !nextStep ||
        !Number.isFinite(answerAt) ||
        !Number.isFinite(nextStepAt) ||
        answerAt >= nextStepAt
      ) {
        return;
      }
      const parentSpanId = matchedStep.primarySpan?.span_id;
      if (!parentSpanId) return;
      const group = grouped.get(parentSpanId) || [];
      group.push(answer);
      grouped.set(parentSpanId, group);
    });
    return grouped;
  }, [visibleAnswers, steps]);
  const placedAnswerKeys = useMemo(
    () =>
      stepsExpanded
        ? new Set([...answersBySpan.values()].flat().map(messageKey))
        : new Set<string>(),
    [answersBySpan, stepsExpanded],
  );
  const questionText = question ? messageContent(question) : "";
  const questionLabel = question
    ? evidenceLabel(question, "user")
    : "问题未记录";
  const summaryLabel =
    attemptStatus === "accepted"
      ? "已接收，等待启动"
      : attemptStatus === "waiting_approval"
      ? "等待审批"
      : attemptStatus === "failed" ||
        attemptStatus === "timed_out" ||
        attemptStatus === "rejected"
      ? statusLabel(attemptStatus)
      : attemptStatus === "cancelled"
      ? "已停止"
      : isTerminal(attemptStatus)
      ? "已完成"
      : "执行中";
  const summaryParts = [
    `${summaryLabel} ${steps.length} 个步骤`,
    durationUs == null
      ? "耗时未记录"
      : `耗时 ${(durationUs / 1_000_000).toFixed(2)} 秒`,
  ];

  useEffect(() => {
    if (!fullscreen) return;
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !event.isComposing) {
        event.preventDefault();
        setFullscreen(false);
      }
    };
    document.addEventListener("keydown", closeOnEscape);
    return () => document.removeEventListener("keydown", closeOnEscape);
  }, [fullscreen]);

  const loadMoreEvents = async () => {
    if (!eventCursor || eventsLoading) return;
    setEventsLoading(true);
    setEventsError(false);
    const params = new URLSearchParams({ limit: "100", cursor: eventCursor });
    try {
      const page = await request<EventPage>(
        `/agent-observability/runs/${encodeURIComponent(
          runId,
        )}/events?${params}`,
      );
      setLoadedEventPages((old) => mergeEventPages(old, page.items || []));
      setEventCursor(page.next_cursor || null);
    } catch {
      setEventsError(true);
    } finally {
      setEventsLoading(false);
    }
  };

  const loadMoreAnswersPage = async () => {
    if (!conversationCursor || loadMoreAnswers) return;
    setLoadMoreAnswers(true);
    setConversationError(null);
    const pageCursor = conversationCursor;
    const params = new URLSearchParams({
      attempt_id: attemptId,
      cursor: pageCursor,
    });
    try {
      const page = await request<ConversationPage>(
        `/agent-observability/runs/${encodeURIComponent(
          runId,
        )}/conversation?${params}`,
      );
      if (page.attempt_id !== attemptId) return;
      if (page.question?.status !== "already_returned")
        setQuestion((old) => old || page.question);
      setAnswers((current) =>
        mergeAnswers(
          current,
          (page.answers || []).map((item) => ({
            ...item,
            pageCursor,
            chunks: item.message_chunk ? [item.message_chunk] : [],
          })),
          pageCursor,
        ),
      );
      setConversationCursor(page.next_cursor || null);
    } catch {
      setConversationError("unavailable");
    } finally {
      setLoadMoreAnswers(false);
    }
  };

  const loadAnswerChunk = async (message: ConversationMessage) => {
    if (!message.evidence_cursor || loadingAnswerKey) return;
    const key = messageKey(message);
    setLoadingAnswerKey(key);
    setAnswerChunkError(null);
    const params = new URLSearchParams({
      attempt_id: attemptId,
      evidence_cursor: message.evidence_cursor,
    });
    if (message.pageCursor) params.set("cursor", message.pageCursor);
    try {
      const page = await request<ConversationPage>(
        `/agent-observability/runs/${encodeURIComponent(
          runId,
        )}/conversation?${params}`,
      );
      const replacement = [page.question, ...(page.answers || [])].find(
        (item) => item?.evidence_ref === message.evidence_ref,
      );
      if (!replacement?.message_chunk) throw new Error("continuation_missing");
      const update = (item: ConversationMessage) => {
        if (messageKey(item) !== key) return item;
        const chunks = [...(item.chunks || []), replacement.message_chunk!];
        const next = { ...item, ...replacement, chunks };
        if (!replacement.has_more) {
          try {
            next.message = joinEvidenceChunks(chunks);
            next.status = "available";
            next.has_more = false;
            next.evidence_cursor = null;
          } catch {
            setAnswerChunkError(key);
          }
        }
        return next;
      };
      if (question && messageKey(question) === key)
        setQuestion(update(question));
      setAnswers((current) => current.map(update));
    } catch {
      setAnswerChunkError(key);
    } finally {
      setLoadingAnswerKey(null);
    }
  };

  const moveFocus = (offset: number) => {
    const entries = Array.from(
      panel.current?.querySelectorAll<HTMLElement>(
        '[data-testid="message-flow-entry"]',
      ) || [],
    ).filter(
      (entry) =>
        !entry.closest("[hidden]") && !entry.closest('[aria-hidden="true"]'),
    );
    if (!entries.length) return;
    const current = entries.indexOf(lastFocusedEntry.current as HTMLElement);
    const index = Math.max(0, Math.min(entries.length - 1, current + offset));
    entries[index].focus();
    lastFocusedEntry.current = entries[index];
    entries[index].scrollIntoView?.({ block: "nearest" });
  };

  const copyFlow = async () => {
    const copied = [
      questionText || (question ? questionLabel : "问题未记录"),
      `助手 · ${summaryParts.join(" · ")}`,
      ...(stepsExpanded
        ? steps.map(
            (step, index) =>
              `${stepLabel(step)} · ${stepName(step, index)} · ${stepStatus(
                step,
              )}`,
          )
        : []),
      ...visibleAnswers.map(
        (answer) =>
          messageContent(answer) || evidenceLabel(answer, "assistant"),
      ),
    ]
      .filter(Boolean)
      .join("\n\n");
    setCopyStatus(
      (await copyToClipboard(copied)) ? "消息流已复制" : "复制失败",
    );
  };

  const sessionQuery = new URLSearchParams();
  if (rootQuestionKey) sessionQuery.set("focus", rootQuestionKey);
  if (tenantKey) sessionQuery.set("tenant_id", tenantKey);
  if (tenantKey && agentKey) sessionQuery.set("agent_id", agentKey);
  if (new URLSearchParams(location.search).get("hideMenu") === "true") {
    sessionQuery.set("hideMenu", "true");
  }
  const sessionReturn = new URLSearchParams();
  const currentParams = new URLSearchParams(location.search);
  for (const key of [
    "window_start",
    "window_end",
    "status",
    "sort_by",
    "tenant_id",
    "agent_id",
    "hideMenu",
  ]) {
    const value = currentParams.get(key);
    if (value) sessionReturn.set(key, value);
  }
  if (sessionReturn.toString())
    sessionQuery.set("list_search", sessionReturn.toString());
  const timelineReturn =
    record(location.state) && typeof location.state.timelineReturn === "string"
      ? location.state.timelineReturn
      : `${location.pathname}${location.search}`;
  const actions = (
    <div className={styles.actions}>
      {chatKey && (
        <Link
          className={styles.toolbarLink}
          to={{
            pathname: `/agent-observability/sessions/${encodeURIComponent(
              chatKey,
            )}`,
            search: sessionQuery.toString(),
          }}
          state={{ timelineReturn }}
        >
          <ExternalLink size={15} /> 查看会话诊断
        </Link>
      )}
      <Button
        size="small"
        className={styles.toolbarButton}
        onClick={() => void copyFlow()}
        icon={<Copy size={15} />}
      >
        复制消息流
      </Button>
      <Button
        size="small"
        className={styles.toolbarButton}
        onClick={() => setFullscreen((value) => !value)}
        icon={fullscreen ? <Minimize2 size={15} /> : <Maximize2 size={15} />}
      >
        {fullscreen ? "退出全屏" : "全屏"}
      </Button>
    </div>
  );
  const actionTarget = fullscreen ? panel.current : toolbarHost;
  const actionBar = actionTarget ? (
    createPortal(actions, actionTarget)
  ) : (
    <div className={styles.toolbar}>{actions}</div>
  );

  return (
    <>
      {actionBar}
      <section
        ref={panel}
        className={`${styles.panel} ${fullscreen ? styles.fullscreen : ""}`}
        aria-label="消息流"
        tabIndex={0}
        role="region"
        onFocusCapture={(event) => {
          const entry = (event.target as HTMLElement).closest<HTMLElement>(
            '[data-testid="message-flow-entry"]',
          );
          if (entry) lastFocusedEntry.current = entry;
        }}
      >
        {copyStatus && (
          <span className={styles.copyStatus} role="status">
            {copyStatus}
          </span>
        )}
        <div className={styles.content}>
          {(conversationError || eventsError) && (
            <p role="alert" className={styles.error}>
              {conversationError === "forbidden"
                ? "无权查看会话正文"
                : conversationError
                ? "对话加载失败"
                : "事件加载失败"}
              <Button
                size="small"
                onClick={() => {
                  if (conversationError)
                    setConversationRetry((value) => value + 1);
                  if (eventsError) setEventRetry((value) => value + 1);
                }}
              >
                重试
              </Button>
            </p>
          )}
          {conversationLoading && !question && answers.length === 0 && (
            <Spin size="small" />
          )}
          <div className={styles.readingColumn}>
            <QuestionBubble
              message={question}
              label={questionLabel}
              onLoadChunk={loadAnswerChunk}
              loadingKey={loadingAnswerKey}
              errorKey={answerChunkError}
            />
            <section className={styles.assistant} aria-label="智能助手回复">
              <header className={styles.assistantHeader}>
                <span className={styles.assistantAvatar}>
                  <Sparkles size={18} />
                </span>
                <strong>智能助手</strong>
                <span>
                  {attemptStatus ? statusLabel(attemptStatus) : "状态未记录"}
                </span>
              </header>
              <button
                type="button"
                className={styles.summary}
                aria-expanded={stepsExpanded}
                onClick={() =>
                  setSummaryExpanded(
                    (value) => !(value ?? expandStepsInitially),
                  )
                }
              >
                {attemptStatus === "failed" ||
                attemptStatus === "timed_out" ||
                attemptStatus === "rejected" ? (
                  <CircleAlert size={17} aria-hidden="true" />
                ) : attemptStatus === "running" ||
                  attemptStatus === "accepted" ? (
                  <Clock3 size={17} aria-hidden="true" />
                ) : (
                  <CheckCircle2 size={17} aria-hidden="true" />
                )}
                <span>{summaryParts.join("　·　")}</span>
                {stepsExpanded ? (
                  <ChevronDown size={17} />
                ) : (
                  <ChevronRight size={17} />
                )}
              </button>
              <ol
                className={styles.steps}
                aria-label="执行步骤"
                hidden={!stepsExpanded}
              >
                {steps.map((step, index) => {
                  const span = step.primarySpan;
                  const isOpen = Boolean(expanded[step.key]);
                  const hasDetails = Boolean(
                    span && ["model", "tool"].includes(step.kind),
                  );
                  const title = stepName(step, index);
                  const jevDecision =
                    step.kind === "guard"
                      ? (span?.jev as ObservedJevDecision | undefined)
                      : undefined;
                  const guardStatus = String(span?.status || "").toLowerCase();
                  const rawHasError = span?.has_error;
                  const guardHasError = Boolean(
                    rawHasError === true ||
                      rawHasError === 1 ||
                      String(span?.technical_status || "").toUpperCase() ===
                        "ERROR" ||
                      span?.error_type,
                  );
                  const jevWaiting =
                    step.kind === "guard" &&
                    ((jevDecision?.action === "approval" &&
                      !jevDecision.failed) ||
                      (!jevDecision && guardStatus === "waiting_approval"));
                  const failed =
                    step.kind === "guard"
                      ? Boolean(
                          jevDecision?.failed ||
                            guardStatus === "failed" ||
                            guardHasError,
                        )
                      : ["failed", "timed_out", "rejected"].includes(
                          String(span?.status || ""),
                        );
                  const negative =
                    failed ||
                    (step.kind === "guard" &&
                      (jevDecision?.action === "block" ||
                        (!jevDecision &&
                          ["rejected", "timed_out"].includes(guardStatus))));
                  const toggle = () => {
                    setExpanded((old) => ({
                      ...old,
                      [step.key]: !old[step.key],
                    }));
                    if (hasDetails)
                      setLoadedDetails((old) => ({ ...old, [step.key]: true }));
                    if (!isOpen) {
                      window.setTimeout(() => {
                        document
                          .querySelector<HTMLElement>(
                            `[data-step-key="${CSS.escape(step.key)}"]`,
                          )
                          ?.scrollIntoView?.({
                            block: "start",
                            behavior: window.matchMedia(
                              "(prefers-reduced-motion: reduce)",
                            ).matches
                              ? "instant"
                              : "smooth",
                          });
                      }, 200);
                    }
                  };
                  return (
                    <li
                      key={step.key}
                      data-step-key={step.key}
                      className={styles.stepItem}
                    >
                      <button
                        type="button"
                        className={styles.stepRow}
                        aria-expanded={isOpen}
                        aria-label={`${stepLabel(step)} ${title}，${stepStatus(
                          step,
                        )}${
                          stepDuration(step) ? `，${stepDuration(step)}` : ""
                        }`}
                        onClick={toggle}
                      >
                        <span
                          className={`${styles.stepIcon} ${
                            negative || step.kind === "exception"
                              ? styles.errorIcon
                              : ""
                          }`}
                          aria-hidden="true"
                        >
                          {step.kind === "tool" ? (
                            <Wrench size={16} />
                          ) : step.kind === "guard" ? (
                            <ShieldAlert size={16} />
                          ) : step.kind === "approval" ? (
                            <ClipboardCheck size={16} />
                          ) : step.kind === "exception" ? (
                            <CircleAlert size={16} />
                          ) : (
                            <MessagesSquare size={16} />
                          )}
                        </span>
                        <span className={styles.stepKind}>
                          {stepLabel(step)}
                        </span>
                        <span className={styles.stepName}>{title}</span>
                        <span
                          className={`${styles.stepStatus} ${
                            negative ? styles.failed : ""
                          }`}
                        >
                          {negative ? (
                            <CircleAlert size={15} aria-hidden="true" />
                          ) : jevWaiting ? (
                            <Clock3 size={15} aria-hidden="true" />
                          ) : (
                            <CheckCircle2 size={15} aria-hidden="true" />
                          )}
                          {stepStatus(step)}
                        </span>
                        <span className={styles.stepDuration}>
                          {stepDuration(step)}
                        </span>
                        <span className={styles.stepChevron} aria-hidden="true">
                          {isOpen ? (
                            <ChevronDown size={17} />
                          ) : (
                            <ChevronRight size={17} />
                          )}
                        </span>
                      </button>
                      {step.exceptionTargetSpanId && (
                        <div className={styles.exceptionLink}>
                          <button
                            type="button"
                            onClick={() =>
                              onLocateException(step.exceptionTargetSpanId!)
                            }
                          >
                            查看异常节点
                          </button>
                        </div>
                      )}
                      {loadedDetails[step.key] && span && hasDetails && (
                        <div className={styles.stepDetail} hidden={!isOpen}>
                          <StepDetails
                            step={step}
                            runId={runId}
                            sourceKey={sourceKey}
                            active={stepsExpanded && isOpen}
                            refreshKey={refreshKey}
                          />
                        </div>
                      )}
                      {step.kind === "approval" && isOpen && (
                        <ApprovalDetails runId={runId} events={step.events} />
                      )}
                      {step.kind === "guard" && span && isOpen && (
                        <div className={styles.stepDetail}>
                          <JevDecisionDetails
                            jev={
                              span.jev as
                                | ObservedJevDecision
                                | undefined
                            }
                          />
                        </div>
                      )}
                      {span &&
                        (answersBySpan.get(span.span_id) || []).map(
                          (answer) => (
                            <AnswerBubble
                              key={messageKey(answer)}
                              message={answer}
                              onLoadChunk={loadAnswerChunk}
                              loadingKey={loadingAnswerKey}
                              errorKey={answerChunkError}
                            />
                          ),
                        )}
                      {step.kind === "subagent" && span && isOpen && (
                        <div className={styles.stepDetail}>
                          <span>
                            {String(
                              span.subagent?.business_subagent_key ||
                                span.name ||
                                "后台任务",
                            )}
                          </span>
                          <span>
                            {statusLabel(
                              String(
                                span.subagent?.result_status ||
                                  span.status ||
                                  "",
                              ),
                            )}
                          </span>
                          <p>
                            {String(
                              span.subagent?.result_summary ||
                                span.subagent?.summary ||
                                "结果摘要未记录",
                            )}
                          </p>
                          {step.events
                            .flatMap((event) => event.metadata?.links || [])
                            .map((relation, relationIndex) => {
                              if (
                                !relation.obs_run_id &&
                                !relation.obs_attempt_id &&
                                !relation.obs_span_id
                              )
                                return null;
                              const query = new URLSearchParams();
                              if (relation.obs_attempt_id)
                                query.set("attempt", relation.obs_attempt_id);
                              if (relation.obs_span_id)
                                query.set("span", relation.obs_span_id);
                              if (currentParams.get("hideMenu") === "true")
                                query.set("hideMenu", "true");
                              return (
                                <Link
                                  key={`${relation.relation_type}-${relationIndex}`}
                                  to={`/agent-observability/runs/${encodeURIComponent(
                                    relation.obs_run_id || runId,
                                  )}${query.toString() ? `?${query}` : ""}`}
                                >
                                  打开关联执行 ›
                                </Link>
                              );
                            })}
                        </div>
                      )}
                    </li>
                  );
                })}
                {!steps.length && !loadingSpans && (
                  <li className={styles.noSteps}>
                    当前 Attempt 暂无已观测步骤
                  </li>
                )}
              </ol>
              {hasMoreSpans && (
                <Button
                  size="small"
                  disabled={loadingSpans}
                  onClick={onLoadMoreSpans}
                >
                  {loadingSpans
                    ? "正在加载…"
                    : `已加载 ${steps.length} 步 · 加载更多`}
                </Button>
              )}
              {loadingSpans && !hasMoreSpans && (
                <span className={styles.loadingMore}>正在更新执行步骤…</span>
              )}
              <div className={styles.answers}>
                {visibleAnswers
                  .filter((answer) => !placedAnswerKeys.has(messageKey(answer)))
                  .map((answer) => (
                    <AnswerBubble
                      key={messageKey(answer)}
                      message={answer}
                      onLoadChunk={loadAnswerChunk}
                      loadingKey={loadingAnswerKey}
                      errorKey={answerChunkError}
                    />
                  ))}
              </div>
              {conversationLoading && (question || answers.length > 0) && (
                <span className={styles.refreshing}>正在更新对话…</span>
              )}
              {conversationCursor && (
                <Button
                  size="small"
                  disabled={loadMoreAnswers}
                  loading={loadMoreAnswers}
                  onClick={() => void loadMoreAnswersPage()}
                >
                  加载更多回复
                </Button>
              )}
              {!conversationLoading && answers.length === 0 && (
                <p className={styles.noAnswer}>
                  {attemptStatus === "running" || attemptStatus === "accepted"
                    ? "助手仍在执行，尚无已记录回复"
                    : attemptStatus === "waiting_approval"
                    ? "等待审批后继续执行"
                    : attemptStatus === "cancelled"
                    ? "本次执行已停止，回复未记录"
                    : attemptStatus === "rejected"
                    ? "本次执行已拒绝"
                    : attemptStatus === "failed" ||
                      attemptStatus === "timed_out"
                    ? "本次执行失败，回复未记录"
                    : "本轮会话回复未记录"}
                </p>
              )}
            </section>
          </div>
          {eventsLoading && <Spin size="small" />}
          {eventCursor && (
            <Button
              size="small"
              disabled={eventsLoading}
              onClick={() => void loadMoreEvents()}
            >
              加载更多事件
            </Button>
          )}
        </div>
        <div className={styles.flowActions}>
          <Button size="small" onClick={() => moveFocus(-1)}>
            ↑ 上一条
          </Button>
          <Button size="small" onClick={() => moveFocus(1)}>
            ↓ 下一条
          </Button>
        </div>
      </section>
    </>
  );
}

function QuestionBubble({
  message,
  label,
  onLoadChunk,
  loadingKey,
  errorKey,
}: {
  message: ConversationMessage | null;
  label: string;
  onLoadChunk: (message: ConversationMessage) => void;
  loadingKey: string | null;
  errorKey: string | null;
}) {
  return (
    <article
      className={styles.question}
      data-testid="message-flow-entry"
      tabIndex={-1}
    >
      <header className={styles.questionHeader}>
        <time>
          {message && messageTime(message)
            ? new Date(messageTime(message)!).toLocaleTimeString()
            : ""}
        </time>
        <strong>用户</strong>
      </header>
      <div className={styles.questionBubble}>
        {message && messageContent(message) ? (
          <Markdown content={messageContent(message)} />
        ) : (
          <span className={styles.bodyState}>{label}</span>
        )}
        {message && message.has_more && (
          <ChunkButton
            message={message}
            onLoadChunk={onLoadChunk}
            loadingKey={loadingKey}
            errorKey={errorKey}
          />
        )}
      </div>
    </article>
  );
}

function ApprovalDetails({
  runId,
  events,
}: {
  runId: string;
  events: FlowEvent[];
}) {
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  const [loading, setLoading] = useState<string | null>(null);
  const [snapshots, setSnapshots] = useState<
    Record<string, { status: string; payload?: Record<string, unknown> }>
  >({});
  const approvals = events.filter((event) => event.approval_request_id);
  const load = async (event: FlowEvent) => {
    const existing = snapshots[event.event_id];
    if (existing) {
      setExpanded((current) => ({
        ...current,
        [event.event_id]: !current[event.event_id],
      }));
      return;
    }
    setLoading(event.event_id);
    try {
      const result = await request<{
        status: string;
        payload?: Record<string, unknown>;
      }>(
        `/agent-observability/runs/${encodeURIComponent(
          runId,
        )}/events/${encodeURIComponent(event.event_id)}/content`,
      );
      setSnapshots((current) => ({ ...current, [event.event_id]: result }));
      setExpanded((current) => ({ ...current, [event.event_id]: true }));
    } catch {
      setSnapshots((current) => ({
        ...current,
        [event.event_id]: { status: "unavailable" },
      }));
      setExpanded((current) => ({ ...current, [event.event_id]: true }));
    } finally {
      setLoading(null);
    }
  };
  return (
    <div className={styles.stepDetail}>
      {approvals.map((event) => (
        <div key={event.event_id} className={styles.approvalDetail}>
          <span>{event.event_name}</span>
          <Button
            size="small"
            loading={loading === event.event_id}
            onClick={() => void load(event)}
          >
            {expanded[event.event_id] ? "收起审批内容" : "按需读取审批内容"}
          </Button>
          {expanded[event.event_id] && snapshots[event.event_id] && (
            <div className={styles.approvalContent}>
              {snapshots[event.event_id].status === "available" ? (
                <pre>
                  {JSON.stringify(snapshots[event.event_id].payload, null, 2)}
                </pre>
              ) : (
                evidenceStatusLabels[snapshots[event.event_id].status] ||
                "审批内容暂不可用"
              )}
            </div>
          )}
        </div>
      ))}
    </div>
  );
}

function AnswerBubble({
  message,
  onLoadChunk,
  loadingKey,
  errorKey,
}: {
  message: ConversationMessage;
  onLoadChunk: (message: ConversationMessage) => void;
  loadingKey: string | null;
  errorKey: string | null;
}) {
  const text = messageContent(message);
  const [copyStatus, setCopyStatus] = useState("");
  return (
    <article
      className={styles.answer}
      data-testid="message-flow-entry"
      tabIndex={-1}
    >
      <header className={styles.answerHeader}>
        <time>
          {messageTime(message)
            ? new Date(messageTime(message)!).toLocaleTimeString()
            : ""}
        </time>
        {message.status === "available" && text && (
          <Button
            size="small"
            type="text"
            icon={<Copy size={14} />}
            onClick={() =>
              void copyToClipboard(text).then((copied) =>
                setCopyStatus(copied ? "已复制" : "复制失败"),
              )
            }
          >
            复制回复
          </Button>
        )}
      </header>
      {text ? (
        <div className={styles.answerBody}>
          <Markdown content={text} />
        </div>
      ) : (
        <p className={styles.bodyState}>
          {evidenceLabel(message, "assistant")}
        </p>
      )}
      {message.has_more && (
        <ChunkButton
          message={message}
          onLoadChunk={onLoadChunk}
          loadingKey={loadingKey}
          errorKey={errorKey}
        />
      )}
      {copyStatus && (
        <span className={styles.copyStatus} role="status">
          {copyStatus}
        </span>
      )}
    </article>
  );
}

function ChunkButton({
  message,
  onLoadChunk,
  loadingKey,
  errorKey,
}: {
  message: ConversationMessage;
  onLoadChunk: (message: ConversationMessage) => void;
  loadingKey: string | null;
  errorKey: string | null;
}) {
  const key = messageKey(message);
  if (!message.evidence_cursor)
    return <span className={styles.bodyState}>正文超过单次读取上限</span>;
  return (
    <div className={styles.chunkControl}>
      <Button
        size="small"
        loading={loadingKey === key}
        onClick={() => onLoadChunk(message)}
      >
        {errorKey === key ? "重试读取剩余正文" : "继续读取正文"}
      </Button>
    </div>
  );
}
