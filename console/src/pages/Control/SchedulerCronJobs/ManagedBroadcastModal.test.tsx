import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { schedulerCronApi } from "@/api/modules/schedulerCron";
import { ManagedBroadcastModal } from "./ManagedBroadcastModal";
import type {
  ManagedBroadcastTask,
  ManagedJob,
} from "@/api/types/schedulerCron";

vi.mock("@/components/TenantSelector", () => ({
  TenantSelector: ({ onChange }: { onChange: (ids: string[]) => void }) => (
    <button
      type="button"
      onClick={() =>
        onChange(Array.from({ length: 1001 }, (_, index) => `user-${index}`))
      }
    >
      选择 1001 个接收人
    </button>
  ),
}));
vi.mock("@/api/modules/schedulerCron", () => ({
  schedulerCronApi: {
    currentBroadcast: vi.fn(),
    broadcast: vi.fn(),
    broadcastTask: vi.fn(),
    retryBroadcast: vi.fn(),
  },
}));
const context = {
  actor_id: "u",
  tenant_id: "u",
  source_id: "s",
  agent_id: "a",
};
const job = { id: "j", name: "任务", definition_version: 1 } as ManagedJob;
afterEach(cleanup);
beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(schedulerCronApi.currentBroadcast).mockResolvedValue({
    task: null,
  });
});

it("刷新旧轮进度期间不能开启新轮，避免迟到结果覆盖新轮", async () => {
  const task = {
    task_id: "finished",
    status: "succeeded",
    results: [],
  } as never;
  vi.mocked(schedulerCronApi.currentBroadcast).mockResolvedValue({ task });
  vi.mocked(schedulerCronApi.broadcastTask).mockResolvedValue(task);
  render(
    <ManagedBroadcastModal context={context} job={job} onClose={() => {}} />,
  );
  const nextRound = await screen.findByRole("button", { name: "新一轮分发" });
  const refresh = screen.getByRole("button", { name: /刷新进度/ });
  await waitFor(() => expect(nextRound).not.toBeDisabled());
  let resolve!: (value: typeof task) => void;
  vi.mocked(schedulerCronApi.broadcastTask).mockReturnValueOnce(
    new Promise((done) => {
      resolve = done;
    }),
  );
  fireEvent.click(refresh);
  await waitFor(() => expect(nextRound).toBeDisabled());
  await act(async () => {
    resolve(task);
  });
  await waitFor(() => expect(nextRound).not.toBeDisabled());
  expect(nextRound).toBeInTheDocument();
});

it.each([0, 1001])("提交 %i 个分发目标与散列配置", async (count) => {
  vi.mocked(schedulerCronApi.broadcast).mockResolvedValue({
    task_id: "task",
    status: "queued",
    results: [],
  } as never);
  render(
    <ManagedBroadcastModal context={context} job={job} onClose={() => {}} />,
  );
  if (count) {
    fireEvent.click(screen.getByRole("button", { name: "选择 1001 个接收人" }));
  }
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "开始分发" })).not.toBeDisabled(),
  );
  fireEvent.click(screen.getByRole("button", { name: "开始分发" }));
  await waitFor(() => expect(schedulerCronApi.broadcast).toHaveBeenCalled());
  const body = vi.mocked(schedulerCronApi.broadcast).mock.calls[0][2];
  expect(body).toMatchObject({
    targets: Array.from({ length: count }, (_, index) => ({
      tenant_id: `user-${index}`,
      agent_id: context.agent_id,
    })),
    expected_definition_version: 1,
    enable_offset: true,
    offset_window_hours: 4,
  });
  expect(body).not.toHaveProperty("state");
  expect(body).not.toHaveProperty("enable_batch_dispatch");
});

it("请求失败重发原 request_id，不自动创建新一轮", async () => {
  vi.mocked(schedulerCronApi.broadcast).mockRejectedValue(
    new Error("网络中断"),
  );
  render(
    <ManagedBroadcastModal context={context} job={job} onClose={() => {}} />,
  );
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "开始分发" })).not.toBeDisabled(),
  );
  fireEvent.click(screen.getByRole("button", { name: "开始分发" }));
  await screen.findByText("网络中断");
  await waitFor(() =>
    expect(screen.getByRole("button", { name: /开始分发/ })).not.toBeDisabled(),
  );
  fireEvent.click(screen.getByRole("button", { name: /开始分发/ }));
  await waitFor(() =>
    expect(schedulerCronApi.broadcast).toHaveBeenCalledTimes(2),
  );
  expect(
    vi.mocked(schedulerCronApi.broadcast).mock.calls[0][2].request_id,
  ).toBe(vi.mocked(schedulerCronApi.broadcast).mock.calls[1][2].request_id);
});

it("一键重新分发失败项，提交失败后沿用同一请求并切到新轮", async () => {
  const previous: ManagedBroadcastTask = {
    task_id: "partial",
    source_job_id: job.id,
    status: "partial_failed",
    tenant_count: 3,
    failed_count: 2,
    success_count: 1,
    pending_count: 0,
    sync_status: "completed",
    results: [],
  };
  const queued: ManagedBroadcastTask = {
    ...previous,
    task_id: "retry",
    status: "queued",
    tenant_count: 2,
    failed_count: 0,
    success_count: 0,
    pending_count: 2,
    sync_status: "pending",
  };
  vi.mocked(schedulerCronApi.broadcast).mockResolvedValue({
    ...previous,
    status: "queued",
  });
  vi.mocked(schedulerCronApi.broadcastTask).mockImplementation(
    async (_, __, id) => (id === "partial" ? previous : queued),
  );
  const retry = vi.mocked(schedulerCronApi.retryBroadcast);
  retry
    .mockRejectedValueOnce(new Error("网络中断"))
    .mockResolvedValueOnce(queued);
  render(
    <ManagedBroadcastModal context={context} job={job} onClose={() => {}} />,
  );
  const start = await screen.findByRole("button", { name: "开始分发" });
  await waitFor(() => expect(start).not.toBeDisabled());
  fireEvent.click(start);
  const button = await screen.findByRole("button", { name: "重新分发失败项" });
  fireEvent.click(button);
  await screen.findByText("网络中断");
  fireEvent.click(button);
  await waitFor(() => expect(retry).toHaveBeenCalledTimes(2));
  expect(retry).toHaveBeenCalledWith(
    context,
    job.id,
    "partial",
    expect.any(String),
  );
  expect(retry.mock.calls[1]).toEqual(retry.mock.calls[0]);
  await screen.findByText(/分发 retry.*待处理 2/);
  expect(screen.queryByRole("button", { name: "重新分发失败项" })).toBeNull();
  expect(schedulerCronApi.broadcast).toHaveBeenCalledTimes(1);
});
