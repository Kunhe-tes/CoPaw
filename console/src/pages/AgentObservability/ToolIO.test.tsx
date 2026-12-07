import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import ToolIO from "./ToolIO";

const request = vi.hoisted(() => vi.fn());
vi.mock("../../api/request", () => ({ request }));
afterEach(cleanup);
beforeEach(() => request.mockReset());

it("loads the selected tool direction and renders the raw value", async () => {
  request
    .mockResolvedValueOnce({
      status: "available",
      payload: { payload: { command: "pwd" } },
    })
    .mockResolvedValueOnce({
      status: "available",
      payload: { payload: { stdout: "/workspace" } },
    });
  render(<ToolIO runId="run" spanId="span" sourceKey="source" />);
  fireEvent.click(await screen.findByText("工具参数"));
  expect(await screen.findByText(/command/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: /输\s*出/ }));
  fireEvent.click(await screen.findByText("工具返回值"));
  expect(await screen.findByText(/stdout/)).toBeInTheDocument();
  expect(request.mock.calls.map(([url]) => url)).toEqual([
    expect.stringContaining("direction=input"),
    expect.stringContaining("direction=output"),
  ]);
});

it("reports oversize content explicitly", async () => {
  request.mockResolvedValueOnce({ status: "not_saved", reason: "oversize" });
  render(<ToolIO runId="run" spanId="span" sourceKey="source" />);
  expect(await screen.findByText("内容超过单文档上限，未留存")).toBeInTheDocument();
});
