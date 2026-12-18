import {
  act,
  cleanup,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import InputTokenDistribution from "./InputTokenDistribution";

const request = vi.hoisted(() => vi.fn());
vi.mock("../../api/request", () => ({ request }));
afterEach(() => {
  cleanup();
  request.mockReset();
});

it("keeps a slow request and coalesces refreshes", async () => {
  let complete!: (value: unknown) => void;
  request
    .mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          complete = resolve;
        }),
    )
    .mockResolvedValueOnce({ categories: { user: 20 } });
  const view = render(<InputTokenDistribution runId="run-1" refreshKey={0} />);
  view.rerender(<InputTokenDistribution runId="run-1" refreshKey={1} />);
  view.rerender(<InputTokenDistribution runId="run-1" refreshKey={2} />);
  expect(request).toHaveBeenCalledTimes(1);
  await act(async () => {
    complete({ categories: { system: 10 } });
  });
  expect(await screen.findByText("用户消息")).toBeInTheDocument();
  expect(request).toHaveBeenCalledTimes(2);
});

it("renders sorted nonzero categories and refreshes the whole Run", async () => {
  request
    .mockResolvedValueOnce({ categories: { system: 30, user: 70, other: 0 } })
    .mockResolvedValueOnce({ categories: { tool_result: 10 } });
  const view = render(<InputTokenDistribution runId="run-1" refreshKey={0} />);
  const region = screen.getByRole("region", { name: "输入 Token 分布" });
  await waitFor(() =>
    expect(within(region).getByText("70.0%")).toBeInTheDocument(),
  );
  expect(within(region).getAllByRole("listitem")[0]).toHaveTextContent(
    "用户消息",
  );
  expect(within(region).queryByText("其他")).not.toBeInTheDocument();
  view.rerender(<InputTokenDistribution runId="run-1" refreshKey={1} />);
  expect(await within(region).findByText("工具结果")).toBeInTheDocument();
  expect(request).toHaveBeenCalledWith(
    "/agent-observability/runs/run-1/input-token-distribution",
  );
});

it("shows empty state without coverage or estimate labels", async () => {
  request.mockResolvedValue({ categories: {} });
  render(<InputTokenDistribution runId="run-1" refreshKey={0} />);
  expect(await screen.findByText("暂无数据")).toBeInTheDocument();
  expect(screen.queryByText(/估算|覆盖|部分数据/)).not.toBeInTheDocument();
});
