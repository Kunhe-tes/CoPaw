import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import ModelIO from "./ModelIO";

const request = vi.hoisted(() => vi.fn());
vi.mock("../../api/request", () => ({ request }));
vi.mock("@/api/config", () => ({ getApiUrl: (path: string) => `/api${path}` }));
vi.mock("@/api/authHeaders", () => ({
  buildAuthHeaders: () => ({ "X-User-Id": "user" }),
}));
beforeEach(() => request.mockReset());
afterEach(cleanup);

it("loads the latest user input in structured mode and loads output on demand", async () => {
  const longText = "x".repeat(100000);
  request
    .mockResolvedValueOnce({
      status: "available",
      payload: {
        messages: [{ role: "user", content: longText }],
        kwargs: { tools: [] },
      },
    })
    .mockResolvedValueOnce({
      status: "available",
      payload: {
        completeness: "partial",
        result: { content: [{ type: "text", text: "answer" }] },
      },
    });
  render(<ModelIO runId="run" spanId="span" sourceKey="source" structured />);
  expect(await screen.findByText("用户消息")).toBeInTheDocument();
  expect(document.querySelector("pre")?.textContent).toContain(longText);
  fireEvent.click(screen.getByRole("button", { name: /输\s*出/ }));
  expect(await screen.findByText("部分输出")).toBeInTheDocument();
  expect(request).toHaveBeenCalledTimes(2);
  expect(request.mock.calls[0][0]).toContain("direction=input");
  expect(request.mock.calls[1][0]).toContain("direction=output");
});

it("ignores a late response after switching direction", async () => {
  let resolveInput: (value: unknown) => void = () => {};
  request
    .mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolveInput = resolve;
        }),
    )
    .mockResolvedValueOnce({
      status: "available",
      payload: { result: { content: [] } },
    });
  render(<ModelIO runId="run" spanId="span" sourceKey="source" structured />);
  fireEvent.click(screen.getByRole("button", { name: /输\s*出/ }));
  expect(await screen.findByText("模型返回空内容")).toBeInTheDocument();
  resolveInput({
    status: "available",
    payload: { messages: [{ role: "old", content: "stale" }] },
  });
  await waitFor(() =>
    expect(screen.queryByText("stale")).not.toBeInTheDocument(),
  );
});

it("shows unsupported provider state and raw request messages", async () => {
  request
    .mockResolvedValueOnce({
      status: "available",
      payload: {
        kwargs: { messages: [{ role: "system", content: "prompt" }] },
      },
    })
    .mockResolvedValueOnce({ status: "not_saved", capture: "unsupported" });
  render(<ModelIO runId="run" spanId="span" sourceKey="source" structured />);
  expect(
    await screen.findByText("系统提示与历史上下文 · 1 条"),
  ).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: /输\s*出/ }));
  expect(
    await screen.findByText("Provider 正文采集暂不可用"),
  ).toBeInTheDocument();
});

it("explains why a model snapshot is missing", async () => {
  request.mockResolvedValueOnce({
    status: "not_saved",
    reason: "capture_dropped",
  });
  render(<ModelIO runId="run" spanId="span" sourceKey="source" structured />);
  expect(
    await screen.findByText("未留存 · 正文采集已丢弃（队列或写入失败）"),
  ).toBeInTheDocument();
});

it("shows media positions and reports missing or inaccessible originals", async () => {
  request.mockResolvedValueOnce({
    status: "available",
    payload: {
      messages: [
        {
          role: "user",
          content: [
            { type: "image", media_reference: "/workspace/media/a.png" },
            { type: "audio", media_reference: null },
          ],
        },
      ],
    },
  });
  const fetchMock = vi
    .spyOn(globalThis, "fetch")
    .mockResolvedValueOnce(new Response("missing", { status: 404 }));
  render(<ModelIO runId="run" spanId="span" sourceKey="source" structured />);
  expect(
    await screen.findByText(/图片.*\[0\].content\[0\]/),
  ).toBeInTheDocument();
  expect(screen.getByText(/音频.*\[0\].content\[1\]/)).toBeInTheDocument();
  expect(screen.getAllByText("原内容不可回读")).toHaveLength(1);
  fireEvent.click(screen.getByRole("button", { name: /^查\s*看$/ }));
  await waitFor(() =>
    expect(screen.getAllByText("原内容不可回读")).toHaveLength(2),
  );
  expect(fetchMock).toHaveBeenCalledTimes(1);
  fetchMock.mockRestore();
});

it("keeps input available when only the output snapshot is missing", async () => {
  request
    .mockResolvedValueOnce({
      status: "available",
      payload: { messages: [{ role: "user", content: "input" }] },
    })
    .mockResolvedValueOnce({ status: "not_saved", reason: "snapshot_missing" });
  render(<ModelIO runId="run" spanId="span" sourceKey="source" structured />);
  expect(await screen.findByText("用户消息")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: /输\s*出/ }));
  expect(
    await screen.findByText("未留存 · 已尝试写入，但未读到快照"),
  ).toBeInTheDocument();
  expect(request.mock.calls.map(([path]) => path)).toEqual([
    expect.stringContaining("direction=input"),
    expect.stringContaining("direction=output"),
  ]);
});

it("renders Provider output from choices and retains the complete snapshot in raw mode", async () => {
  request
    .mockResolvedValueOnce({ status: "available", payload: { kwargs: {} } })
    .mockResolvedValueOnce({
      status: "available",
      payload: {
        boundary: "model.request_attempt",
        result: {
          choices: [
            {
              message: {
                role: "assistant",
                content: "模型回复",
                tool_calls: [
                  { function: { name: "lookup", arguments: '{ "id": 3 }' } },
                ],
              },
              finish_reason: "tool_calls",
            },
          ],
          usage: { prompt_tokens: 7 },
        },
      },
    });
  render(<ModelIO runId="run" spanId="span" sourceKey="source" structured />);
  fireEvent.click(screen.getByRole("button", { name: "输出" }));
  expect(await screen.findByText("模型回复")).toBeInTheDocument();
  expect(screen.getByText("lookup · 已请求")).toBeInTheDocument();
  expect(screen.getByText("Usage")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "查看原始数据" }));
  expect(
    screen.getByText(/"boundary": "model.request_attempt"/),
  ).toBeInTheDocument();
  expect(request).toHaveBeenCalledTimes(2);
});

it("keeps tool message identifiers visible beside message content", async () => {
  request
    .mockResolvedValueOnce({ status: "available", payload: { kwargs: {} } })
    .mockResolvedValueOnce({
      status: "available",
      payload: {
        result: {
          choices: [
            {
              message: {
                role: "tool",
                name: "lookup",
                tool_call_id: "call-42",
                content: "found",
              },
            },
          ],
        },
      },
    });
  render(<ModelIO runId="run" spanId="span" sourceKey="source" structured />);
  fireEvent.click(screen.getByRole("button", { name: "输出" }));
  expect(await screen.findByText("found")).toBeInTheDocument();
  expect(screen.getByText("lookup")).toBeInTheDocument();
  expect(screen.getByText("tool_call_id")).toBeInTheDocument();
  expect(screen.getByText("call-42")).toBeInTheDocument();
});

it("keeps the waterfall default in raw mode", async () => {
  request.mockResolvedValueOnce({
    status: "available",
    payload: { messages: [{ role: "user", content: "question" }] },
  });
  render(<ModelIO runId="run" spanId="span" sourceKey="source" />);
  expect(await screen.findByText(/\"messages\"/)).toBeInTheDocument();
  expect(screen.queryByText("用户消息")).not.toBeInTheDocument();
});

it("shows the latest user message, groups older history, and labels thinking and tool requests", async () => {
  request
    .mockResolvedValueOnce({
      status: "available",
      payload: {
        messages: [
          { role: "system", content: "system prompt" },
          { role: "user", content: "older question" },
          { role: "assistant", content: "older answer" },
          { role: "user", content: "latest question" },
        ],
      },
    })
    .mockResolvedValueOnce({
      status: "available",
      payload: {
        result: {
          choices: [
            {
              message: {
                role: "assistant",
                content: "answer",
                reasoning_content: "private reasoning",
                tool_calls: [
                  { function: { name: "choice_tool", arguments: "{}" } },
                ],
              },
            },
          ],
          tool_calls: [
            {
              function: {
                name: "top_level_tool",
                arguments: JSON.stringify({ id: 1 }),
              },
            },
          ],
        },
      },
    });
  render(
    <ModelIO
      runId="run"
      spanId="span"
      sourceKey="source"
      structured
      showBothDirections
    />,
  );
  expect(await screen.findByText("latest question")).toBeInTheDocument();
  expect(screen.getByText("系统提示与历史上下文 · 3 条")).toBeInTheDocument();
  expect(screen.queryByText("system prompt")).not.toBeInTheDocument();
  expect(screen.getByText("思考过程（Thinking）")).toBeInTheDocument();
  expect(screen.queryByText("private reasoning")).not.toBeInTheDocument();
  expect(screen.getByText("choice_tool · 已请求")).toBeInTheDocument();
  expect(screen.getByText("top_level_tool · 已请求")).toBeInTheDocument();
});
