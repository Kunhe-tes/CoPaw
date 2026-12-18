import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router-dom";
import MessageFlow from "./MessageFlow";
import type { FlowEvent, FlowSpan } from "./messageFlowSteps";

const request = vi.hoisted(() => vi.fn());
vi.mock("../../api/request", () => ({ request }));
vi.mock("@/components/agentscope-chat", () => ({
  Markdown: ({ content }: { content: string }) => <div>{content}</div>,
}));
vi.mock("./StepDetails", () => ({
  default: ({ active }: { active: boolean }) => (
    <div data-testid="step-details">
      {active ? "details active" : "details idle"}
    </div>
  ),
}));

afterEach(() => {
  cleanup();
  request.mockReset();
});

function renderFlow({
  spans = [],
  events = [],
  attemptStatus = "succeeded",
  hasMoreSpans = false,
  onLoadMoreSpans = () => {},
  onLocateException = () => {},
}: {
  spans?: FlowSpan[];
  events?: FlowEvent[];
  attemptStatus?: string;
  hasMoreSpans?: boolean;
  onLoadMoreSpans?: () => void;
  onLocateException?: (spanId: string) => void;
} = {}) {
  return render(
    <MemoryRouter>
      <MessageFlow
        runId="run-1"
        attemptId="attempt-2"
        attemptStatus={attemptStatus}
        durationUs={4_000_000}
        spans={spans}
        events={events}
        sourceKey="source-scope"
        refreshKey={0}
        hasMoreSpans={hasMoreSpans}
        loadingSpans={false}
        onLoadMoreSpans={onLoadMoreSpans}
        onLocateException={onLocateException}
      />
    </MemoryRouter>,
  );
}

it("loads the selected Attempt conversation and expands grouped steps on demand", async () => {
  request.mockImplementation((url: string) => {
    if (url.includes("/conversation")) {
      return Promise.resolve({
        scope: "attempt",
        attempt_id: "attempt-2",
        question: {
          message_id: "question-1",
          role: "user",
          status: "available",
          message: {
            content: "Show the result",
            timestamp: "2026-01-01T00:00:00Z",
          },
        },
        answers: [
          {
            message_id: "answer-1",
            role: "assistant",
            status: "available",
            message: {
              content: "The result is 42",
              timestamp: "2026-01-01T00:00:04Z",
            },
          },
        ],
      });
    }
    if (url.includes("/events"))
      return Promise.resolve({ items: [], next_cursor: null });
    return Promise.resolve({ status: "available" });
  });

  render(
    <MemoryRouter>
      <MessageFlow
        runId="run-1"
        attemptId="attempt-2"
        attemptStatus="succeeded"
        durationUs={4_000_000}
        spans={[
          {
            span_id: "model-1",
            attempt_id: "attempt-2",
            parent_span_id: null,
            span_type: "LLM",
            operation: "chat",
            name: "chat",
            started_at: "2026-01-01T00:00:01Z",
            status: "succeeded",
          },
          {
            span_id: "request-1",
            attempt_id: "attempt-2",
            parent_span_id: "model-1",
            span_type: "LLM",
            operation: "request_attempt",
            name: "request_attempt",
            started_at: "2026-01-01T00:00:01Z",
            status: "failed",
            request_attempt_index: 1,
          },
          {
            span_id: "request-2",
            attempt_id: "attempt-2",
            parent_span_id: "model-1",
            span_type: "LLM",
            operation: "request_attempt",
            name: "request_attempt",
            started_at: "2026-01-01T00:00:02Z",
            status: "succeeded",
            request_attempt_index: 2,
          },
          {
            span_id: "tool-1",
            attempt_id: "attempt-2",
            parent_span_id: null,
            span_type: "Tool",
            operation: "execute",
            name: "lookup",
            started_at: "2026-01-01T00:00:03Z",
            status: "succeeded",
          },
        ]}
        events={[]}
        sourceKey="source-scope"
        refreshKey={0}
        hasMoreSpans={false}
        loadingSpans={false}
        onLoadMoreSpans={() => {}}
        onLocateException={() => {}}
      />
    </MemoryRouter>,
  );

  expect(await screen.findByText("Show the result")).toBeInTheDocument();
  expect(await screen.findByText("The result is 42")).toBeInTheDocument();
  expect(request).toHaveBeenCalledWith(
    expect.stringContaining("attempt_id=attempt-2"),
  );
  expect(screen.getAllByRole("button", { name: /模型调用/ })).toHaveLength(1);
  fireEvent.click(screen.getByRole("button", { name: /模型调用/ }));
  expect(await screen.findByTestId("step-details")).toHaveTextContent(
    "details active",
  );
  fireEvent.click(screen.getByRole("button", { name: /模型调用/ }));
  await waitFor(() =>
    expect(screen.getByTestId("step-details")).toHaveTextContent(
      "details idle",
    ),
  );
});

it("shows approval details when an approval step is expanded", async () => {
  request.mockImplementation((url: string) =>
    url.includes("/events")
      ? Promise.resolve({ items: [], next_cursor: null })
      : Promise.resolve({
          scope: "attempt",
          attempt_id: "attempt-2",
          question: { status: "not_recorded" },
          answers: [],
        }),
  );
  renderFlow({
    events: [
      {
        event_id: "approval-1",
        event_name: "approval.requested",
        occurred_at: "2026-01-01T00:00:01Z",
        attempt_id: "attempt-2",
        approval_request_id: "request-1",
      },
    ],
  });

  fireEvent.click(screen.getByRole("button", { name: /工具审批/ }));

  expect(await screen.findByText("按需读取审批内容")).toBeInTheDocument();
});

it("links a failed logical step to its timeline span", () => {
  request.mockImplementation((url: string) =>
    url.includes("/events")
      ? Promise.resolve({ items: [], next_cursor: null })
      : Promise.resolve({
          scope: "attempt",
          attempt_id: "attempt-2",
          question: { status: "not_recorded" },
          answers: [],
        }),
  );
  const onLocateException = vi.fn();
  renderFlow({
    spans: [
      {
        span_id: "tool-failed",
        attempt_id: "attempt-2",
        span_type: "Tool",
        operation: "execute",
        name: "lookup",
        started_at: "2026-01-01T00:00:01Z",
        status: "failed",
      },
    ],
    onLocateException,
  });

  fireEvent.click(screen.getByRole("button", { name: "查看异常节点" }));

  expect(onLocateException).toHaveBeenCalledWith("tool-failed");
});

it("reports loaded logical steps instead of raw spans", () => {
  request.mockImplementation((url: string) =>
    url.includes("/events")
      ? Promise.resolve({ items: [], next_cursor: null })
      : Promise.resolve({
          scope: "attempt",
          attempt_id: "attempt-2",
          question: { status: "not_recorded" },
          answers: [],
        }),
  );
  renderFlow({
    hasMoreSpans: true,
    spans: [
      {
        span_id: "model-1",
        attempt_id: "attempt-2",
        parent_span_id: null,
        span_type: "LLM",
        operation: "chat",
        name: "chat",
        started_at: "2026-01-01T00:00:01Z",
        status: "succeeded",
      },
      {
        span_id: "request-1",
        attempt_id: "attempt-2",
        parent_span_id: "model-1",
        span_type: "LLM",
        operation: "request_attempt",
        name: "request_attempt",
        started_at: "2026-01-01T00:00:01Z",
        status: "succeeded",
      },
      {
        span_id: "tool-next",
        attempt_id: "attempt-2",
        span_type: "Tool",
        operation: "execute",
        name: "next",
        started_at: "2026-01-01T00:00:03Z",
        status: "succeeded",
      },
    ],
  });

  expect(
    screen.getByRole("button", { name: "已加载 2 步 · 加载更多" }),
  ).toBeInTheDocument();
});

it("keeps child request replies visible when their logical step is collapsed", async () => {
  request.mockImplementation((url: string) =>
    url.includes("/events")
      ? Promise.resolve({ items: [], next_cursor: null })
      : Promise.resolve({
          scope: "attempt",
          attempt_id: "attempt-2",
          question: { status: "not_recorded" },
          answers: [
            {
              message_id: "answer-child",
              span_id: "request-1",
              status: "available",
              message: {
                content: "Reply after child request",
                timestamp: "2026-01-01T00:00:02Z",
              },
            },
          ],
        }),
  );
  renderFlow({
    spans: [
      {
        span_id: "model-1",
        attempt_id: "attempt-2",
        span_type: "LLM",
        operation: "chat",
        name: "chat",
        started_at: "2026-01-01T00:00:01Z",
        status: "succeeded",
      },
      {
        span_id: "request-1",
        attempt_id: "attempt-2",
        parent_span_id: "model-1",
        span_type: "LLM",
        operation: "request_attempt",
        name: "request_attempt",
        started_at: "2026-01-01T00:00:01Z",
        status: "succeeded",
      },
      {
        span_id: "tool-next",
        attempt_id: "attempt-2",
        span_type: "Tool",
        operation: "execute",
        name: "next",
        started_at: "2026-01-01T00:00:03Z",
        status: "succeeded",
      },
    ],
  });

  expect(
    await screen.findByText("Reply after child request"),
  ).toBeInTheDocument();
});

it("moves focus across visible message entries after a navigation button click", async () => {
  request.mockImplementation((url: string) =>
    url.includes("/events")
      ? Promise.resolve({ items: [], next_cursor: null })
      : Promise.resolve({
          scope: "attempt",
          attempt_id: "attempt-2",
          question: { status: "not_recorded" },
          answers: [
            {
              message_id: "answer-1",
              status: "available",
              message: { content: "First visible reply" },
            },
          ],
        }),
  );
  renderFlow();

  await screen.findByText("First visible reply");
  const entry = screen.getAllByTestId("message-flow-entry");
  fireEvent.focus(entry[0]);
  fireEvent.click(screen.getByRole("button", { name: "↓ 下一条" }));

  expect(entry[1]).toHaveFocus();
});

it("deduplicates paged replies by message identity when evidence references differ", async () => {
  request.mockImplementation((url: string) => {
    if (url.includes("/events"))
      return Promise.resolve({ items: [], next_cursor: null });
    if (url.includes("cursor="))
      return Promise.resolve({
        scope: "attempt",
        attempt_id: "attempt-2",
        question: { status: "already_returned" },
        answers: [
          {
            message_id: "answer-duplicate",
            occurrence_id: 4,
            evidence_ref: "event-link-b",
            status: "available",
            message: { content: "Same reply" },
          },
        ],
        next_cursor: null,
      });
    return Promise.resolve({
      scope: "attempt",
      attempt_id: "attempt-2",
      question: { status: "not_recorded" },
      answers: [
        {
          message_id: "answer-duplicate",
          occurrence_id: 4,
          evidence_ref: "event-link-a",
          status: "available",
          message: { content: "Same reply" },
        },
      ],
      next_cursor: "next-page",
    });
  });
  renderFlow();

  expect(await screen.findByText("Same reply")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "加载更多回复" }));

  await waitFor(() =>
    expect(screen.getAllByText("Same reply")).toHaveLength(1),
  );
});

it("shows Jev decision details in the message flow", async () => {
  request.mockImplementation((url: string) =>
    url.includes("/events")
      ? Promise.resolve({ items: [], next_cursor: null })
      : Promise.resolve({
          scope: "attempt",
          attempt_id: "attempt-2",
          question: { status: "not_recorded" },
          answers: [],
        }),
  );
  renderFlow({
    spans: [
      {
        span_id: "jev-1",
        attempt_id: "attempt-2",
        parent_span_id: null,
        span_type: "Guard",
        operation: "jev.user_input",
        name: "jev",
        started_at: "2026-01-01T00:00:01Z",
        status: "rejected",
        jev: {
          stage: "user_input",
          action: "block",
          reason_codes: ["prompt_injection", "credential_exposure"],
          scores: { prompt_injection: 0.9, credential_exposure: 0.75 },
        },
      },
    ],
  });
  fireEvent.click(
    await screen.findByRole("button", { name: /Jev 判定/ }),
  );
  expect(await screen.findByText(/命中风险：/)).toHaveTextContent(
    "提示词注入、凭证窃取与暴露",
  );
  expect(screen.getByText(/风险评分：/)).toHaveTextContent(
    "提示词注入 0.9000",
  );
  expect(screen.getAllByText(/已阻断/).length).toBeGreaterThan(0);
});

it("handles failed and metadata-less Jev guard steps", async () => {
  request.mockImplementation((url: string) =>
    url.includes("/events")
      ? Promise.resolve({ items: [], next_cursor: null })
      : Promise.resolve({
          scope: "attempt",
          attempt_id: "attempt-2",
          question: { status: "not_recorded" },
          answers: [],
        }),
  );
  renderFlow({
    spans: [
      {
        span_id: "jev-failed",
        attempt_id: "attempt-2",
        parent_span_id: null,
        span_type: "Guard",
        operation: "jev.shell",
        name: "jev",
        tool_key: "execute_shell_command",
        started_at: "2026-01-01T00:00:01Z",
        status: "failed",
        jev: { stage: "shell", action: "allow", failed: true },
      },
      {
        span_id: "jev-truncated",
        attempt_id: "attempt-2",
        parent_span_id: null,
        span_type: "Guard",
        operation: "jev.user_input",
        name: "jev",
        started_at: "2026-01-01T00:00:02Z",
        status: "running",
      },
    ],
  });
  expect(
    await screen.findByText(/调用失败，已放行/),
  ).toBeInTheDocument();
  const guards = screen.getAllByRole("button", { name: /Jev 判定/ });
  fireEvent.click(guards[1]);
  expect(
    await screen.findByText("Jev 判定数据未记录"),
  ).toBeInTheDocument();
});

it("uses non-success status icons for guard spans without Jev metadata", async () => {
  request.mockImplementation((url: string) =>
    url.includes("/events")
      ? Promise.resolve({ items: [], next_cursor: null })
      : Promise.resolve({
          scope: "attempt",
          attempt_id: "attempt-2",
          question: { status: "not_recorded" },
          answers: [],
        }),
  );
  renderFlow({
    spans: [
      {
        span_id: "guard-rejected",
        attempt_id: "attempt-2",
        parent_span_id: null,
        span_type: "Guard",
        operation: "jev.shell",
        name: "jev",
        started_at: "2026-01-01T00:00:01Z",
        status: "rejected",
      },
      {
        span_id: "guard-waiting",
        attempt_id: "attempt-2",
        parent_span_id: null,
        span_type: "Guard",
        operation: "jev.user_input",
        name: "jev",
        started_at: "2026-01-01T00:00:02Z",
        status: "waiting_approval",
      },
    ],
  });
  const rejected = await screen.findByRole("button", { name: /已阻断/ });
  expect(rejected.querySelector(".lucide-circle-alert")).not.toBeNull();
  expect(rejected.querySelector(".lucide-check-circle-2")).toBeNull();
  const waiting = screen.getByRole("button", { name: /等待审批/ });
  expect(waiting.querySelector(".lucide-clock-3")).not.toBeNull();
});
