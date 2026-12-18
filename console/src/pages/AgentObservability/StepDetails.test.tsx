import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import StepDetails from "./StepDetails";
import type { MessageFlowStep } from "./messageFlowSteps";

const request = vi.hoisted(() => vi.fn());
vi.mock("../../api/request", () => ({ request }));
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
beforeEach(() => request.mockReset());

const modelStep: MessageFlowStep = {
  key: "span:model",
  kind: "model",
  primarySpan: {
    span_id: "model",
    attempt_id: "attempt-1",
    span_type: "LLM",
    operation: "chat",
    name: "分析用户需求",
    started_at: null,
    status: "success",
  },
  detailSpans: [
    {
      span_id: "request-1",
      attempt_id: "attempt-1",
      parent_span_id: "model",
      span_type: "LLM",
      operation: "request_attempt",
      name: "DeepSeek V3",
      started_at: null,
      status: "success",
      input_tokens: 42,
      output_tokens: 7,
    },
  ],
  events: [],
  at: null,
};

it("waits for activation and loads both directions from the owning request span", async () => {
  request
    .mockResolvedValueOnce({
      status: "available",
      payload: { messages: [{ role: "user", content: "question" }] },
    })
    .mockResolvedValueOnce({
      status: "available",
      payload: { result: { content: [{ type: "text", text: "answer" }] } },
    });
  const props = {
    step: modelStep,
    runId: "run",
    sourceKey: "source",
    active: false,
    refreshKey: 0,
  };
  const { rerender } = render(<StepDetails {...props} />);
  expect(request).not.toHaveBeenCalled();

  rerender(<StepDetails {...props} active />);
  expect(await screen.findByText("模型输入")).toBeInTheDocument();
  expect(await screen.findByText("模型输出")).toBeInTheDocument();
  expect(await screen.findByText("answer")).toBeInTheDocument();
  expect(request).toHaveBeenCalledTimes(2);
  expect(request.mock.calls[0][0]).toContain("/spans/request-1/model-io");
  expect(request.mock.calls.map(([url]) => url)).toEqual(
    expect.arrayContaining([
      expect.stringContaining("direction=input"),
      expect.stringContaining("direction=output"),
    ]),
  );

  rerender(<StepDetails {...props} active />);
  expect(request).toHaveBeenCalledTimes(2);
});

it("retries only the selected direction and refreshes on request", async () => {
  request
    .mockResolvedValueOnce({ status: "unavailable" })
    .mockResolvedValueOnce({
      status: "available",
      payload: { result: { content: [{ type: "text", text: "out" }] } },
    })
    .mockResolvedValueOnce({
      status: "available",
      payload: { messages: [{ role: "user", content: "retry input" }] },
    });
  render(
    <StepDetails
      step={modelStep}
      runId="run"
      sourceKey="source"
      active
      refreshKey={0}
    />,
  );
  expect(await screen.findByText("正文暂不可用")).toBeInTheDocument();
  expect(await screen.findByText("out")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: /重\s*试/ }));
  await waitFor(() => expect(request).toHaveBeenCalledTimes(3));
  expect(request.mock.calls[2][0]).toContain("direction=input");
});

it("refreshes the selected snapshot and shows typed tool parameters", async () => {
  request
    .mockResolvedValueOnce({
      status: "pending",
      payload: { payload: { command: "pwd", enabled: false } },
    })
    .mockResolvedValueOnce({
      status: "pending",
      payload: { payload: [{ name: "file-a", size: 1 }] },
    })
    .mockResolvedValueOnce({
      status: "available",
      payload: { payload: { command: "ls", enabled: true } },
    })
    .mockResolvedValueOnce({
      status: "available",
      payload: { payload: [{ name: "file-b", size: 2 }] },
    });
  const step: MessageFlowStep = {
    key: "span:tool",
    kind: "tool",
    primarySpan: {
      span_id: "tool-span",
      attempt_id: "attempt-1",
      span_type: "Tool",
      operation: "execute",
      name: "query_fund_positions",
      tool_key: "query_fund_positions",
      started_at: null,
      status: "success",
    },
    detailSpans: [],
    events: [],
    at: null,
  };
  const props = {
    step,
    runId: "run",
    sourceKey: "source",
    active: true,
    refreshKey: 0,
  };
  const { rerender } = render(<StepDetails {...props} />);
  const pendingStates = await screen.findAllByRole("status");
  expect(pendingStates).toHaveLength(2);
  pendingStates.forEach((state) => expect(state).toHaveTextContent("待写入"));
  expect(await screen.findByText("工具输出")).toBeInTheDocument();
  expect(request).toHaveBeenCalledTimes(2);
  rerender(<StepDetails {...props} refreshKey={1} />);
  await waitFor(() => expect(request).toHaveBeenCalledTimes(4));
  expect(request.mock.calls[0][0]).toContain("/spans/tool-span/tool-io");
  expect(request.mock.calls[1][0]).toContain("/spans/tool-span/tool-io");
  expect(await screen.findByText("ls")).toBeInTheDocument();
});

it("deduplicates concurrent reads and keeps retry snapshots when switching", async () => {
  request.mockResolvedValue({
    status: "available",
    payload: { messages: [{ role: "user", content: "cached" }] },
  });
  request
    .mockResolvedValueOnce({
      status: "available",
      payload: { messages: [{ role: "user", content: "latest" }] },
    })
    .mockResolvedValueOnce({
      status: "available",
      payload: { messages: [{ role: "user", content: "earlier" }] },
    });
  const retryStep: MessageFlowStep = {
    ...modelStep,
    detailSpans: [
      ...modelStep.detailSpans,
      {
        ...modelStep.detailSpans[0],
        span_id: "request-2",
        request_attempt_index: 2,
      },
    ],
  };
  const props = {
    step: retryStep,
    runId: "run",
    sourceKey: "source",
    active: true,
    refreshKey: 0,
  };
  render(
    <>
      <StepDetails {...props} />
      <StepDetails {...props} />
    </>,
  );
  await waitFor(() => expect(request).toHaveBeenCalledTimes(2));
  expect(await screen.findAllByText("用户消息")).toHaveLength(2);
  const pickers = screen.getAllByRole("combobox", { name: "模型请求轮次" });
  fireEvent.change(pickers[0], { target: { value: "request-1" } });
  await waitFor(() => expect(request).toHaveBeenCalledTimes(4));
  fireEvent.change(pickers[0], { target: { value: "request-2" } });
  expect(pickers[0]).toHaveValue("request-2");
  expect(request).toHaveBeenCalledTimes(4);
});
