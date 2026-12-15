import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import ToolIO from "./ToolIO";

const request = vi.hoisted(() => vi.fn());
vi.mock("../../api/request", () => ({ request }));
afterEach(cleanup);
beforeEach(() => request.mockReset());

it("shows typed parameters and reuses the loaded snapshot across modes and sizes", async () => {
  vi.stubGlobal("isSecureContext", true);
  const writeText = vi.fn().mockResolvedValue(undefined);
  vi.stubGlobal(
    "navigator",
    Object.assign(Object.create(navigator), {
      clipboard: { writeText },
    }),
  );
  request
    .mockResolvedValueOnce({
      status: "available",
      payload: { payload: { command: "pwd", enabled: false, limit: 0 } },
    })
    .mockResolvedValueOnce({
      status: "available",
      payload: {
        payload: Array.from({ length: 11 }, (_, i) => ({
          name: `file-${i}`,
          size: i,
        })),
      },
    });
  try {
    render(<ToolIO runId="run" spanId="span" sourceKey="source" structured />);
    expect(await screen.findByText("command")).toBeInTheDocument();
    expect(screen.getByText("boolean")).toBeInTheDocument();
    expect(screen.getByText("false")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "查看原始数据" }));
    expect(screen.getByText(/"command": "pwd"/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /复\s*制/ }));
    expect(await screen.findByText("已复制原始正文")).toBeInTheDocument();
    expect(writeText).toHaveBeenCalledWith(
      JSON.stringify({ command: "pwd", enabled: false, limit: 0 }, null, 2),
    );
    fireEvent.click(screen.getByRole("button", { name: "展开查看" }));
    expect(await screen.findByRole("dialog")).toBeInTheDocument();
    expect(screen.getByText(/"command": "pwd"/)).toBeInTheDocument();
    expect(request).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole("button", { name: /输\s*出/ }));
    expect(await screen.findByText(/"name": "file-0"/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "可视化" }));
    expect(await screen.findByText("file-0")).toBeInTheDocument();
    expect(screen.getByText("已显示 10 / 11 项")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "显示更多" }));
    expect(screen.getByText("file-10")).toBeInTheDocument();
    expect(request.mock.calls.map(([url]) => url)).toEqual([
      expect.stringContaining("direction=input"),
      expect.stringContaining("direction=output"),
    ]);
  } finally {
    vi.unstubAllGlobals();
  }
});

it("reports oversize content explicitly", async () => {
  request.mockResolvedValueOnce({ status: "not_saved", reason: "oversize" });
  render(<ToolIO runId="run" spanId="span" sourceKey="source" structured />);
  expect(
    await screen.findByText("内容超过单文档上限，未留存"),
  ).toBeInTheDocument();
});

it("keeps the waterfall default in raw mode", async () => {
  request.mockResolvedValueOnce({
    status: "available",
    payload: { payload: { command: "pwd" } },
  });
  render(<ToolIO runId="run" spanId="span" sourceKey="source" />);
  expect(await screen.findByText(/\"command\"/)).toBeInTheDocument();
  expect(screen.queryByText("command")).not.toBeInTheDocument();
});
