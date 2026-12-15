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
