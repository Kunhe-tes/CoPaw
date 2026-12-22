import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import ChannelCronMigration from "./index";

const api = vi.hoisted(() => ({
  channelJobs: vi.fn(),
  channelRecent: vi.fn(),
  channelConfirm: vi.fn(),
}));
vi.mock("@/api/modules/cronMigration", () => ({ cronMigrationApi: api }));
vi.mock("@/api/cronTaskContext", () => ({
  cronAccessKey: () => "channel",
  currentCronContext: () => ({ source_id: "bank" }),
}));
vi.mock("@/stores/iframeStore", () => ({
  useIframeStore: (selector: (state: { manager: boolean }) => unknown) =>
    selector({ manager: true }),
}));
vi.mock("@/stores/agentStore", () => ({
  useAgentStore: () => "default",
}));

afterEach(cleanup);

it("展示匹配总量和子任务计数，服务端翻页并清空上页选择", async () => {
  api.channelRecent.mockResolvedValue({ items: [] });
  api.channelJobs.mockImplementation((_context, params: URLSearchParams) => {
    const page = params.get("page");
    return Promise.resolve({
      items: [
        {
          job_id: page === "2" ? "independent" : "parent",
          name: page === "2" ? "独立任务甲" : "父任务甲",
          tenant_id: "alice",
          agent_id: "default",
          migration_status: "not_migrated",
          child_count: page === "2" ? 0 : 7,
          cron_expr: page === "2" ? "*/10 * * * *" : "15 9 * * 1-5",
        },
      ],
      total: 21,
      task_total: 28,
    });
  });
  render(<ChannelCronMigration />);
  const parent = await screen.findByText("父任务甲");
  expect(screen.getByRole("status")).toHaveTextContent(/^共 28 个任务$/);
  expect(
    screen.getByRole("columnheader", { name: "子任务数" }),
  ).toBeInTheDocument();
  expect(
    screen.getByRole("columnheader", { name: "Cron 表达式" }),
  ).toBeInTheDocument();
  const parentRow = within(parent.closest("tr")!);
  expect(parentRow.getByRole("cell", { name: "7" })).toBeInTheDocument();
  expect(
    parentRow.getByRole("cell", { name: "15 9 * * 1-5" }),
  ).toBeInTheDocument();
  fireEvent.click(parentRow.getByRole("checkbox"));
  expect(screen.getByRole("button", { name: "预览迁移（1）" })).toBeEnabled();
  fireEvent.click(screen.getByTitle("2"));
  expect(await screen.findByText("独立任务甲")).toBeInTheDocument();
  expect(
    screen.getByRole("cell", { name: "*/10 * * * *" }),
  ).toBeInTheDocument();
  expect(screen.getByRole("status")).toHaveTextContent(/^共 28 个任务$/);
  expect(screen.queryByText("父任务甲")).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "预览迁移（0）" })).toBeDisabled();
  expect(api.channelJobs.mock.lastCall?.[1].toString()).toBe("page=2&limit=20");

  const search = screen.getByRole("searchbox", { name: "任务名或 ID" });
  fireEvent.change(search, { target: { value: "父任务甲" } });
  fireEvent.keyDown(search, { key: "Enter", code: "Enter" });
  await waitFor(() => {
    const params = api.channelJobs.mock.lastCall?.[1] as URLSearchParams;
    expect(params.get("page")).toBe("1");
    expect(params.get("query")).toBe("父任务甲");
  });
});

it("输入多个名字后按名称模糊排除并从第一页重新加载", async () => {
  api.channelJobs.mockReset();
  api.channelRecent.mockReset();
  api.channelConfirm.mockReset();
  api.channelRecent.mockResolvedValue({ items: [] });
  api.channelJobs.mockResolvedValue({
    items: [
      {
        job_id: "parent",
        name: "父任务甲",
        tenant_id: "alice",
        agent_id: "default",
        migration_status: "not_migrated",
        child_count: 0,
        cron_expr: "15 9 * * 1-5",
      },
    ],
    total: 1,
    task_total: 1,
  });
  render(<ChannelCronMigration />);
  const parent = await screen.findByText("父任务甲");
  fireEvent.click(within(parent.closest("tr")!).getByRole("checkbox"));
  expect(screen.getByRole("button", { name: "预览迁移（1）" })).toBeEnabled();

  fireEvent.change(screen.getByRole("textbox", { name: "排除任务名" }), {
    target: { value: " 巡检, ，测试\n日报\n测试；" },
  });
  fireEvent.click(screen.getByRole("button", { name: "应用排除" }));
  await waitFor(() => {
    const params = api.channelJobs.mock.lastCall?.[1] as URLSearchParams;
    expect(params.getAll("exclude_name")).toEqual(["巡检", "测试", "日报"]);
    expect(params.get("page")).toBe("1");
    expect(params.has("query")).toBe(false);
  });
  expect(screen.getByRole("button", { name: "预览迁移（0）" })).toBeDisabled();
  expect(screen.getByRole("status")).toHaveTextContent(
    "共 1 个任务（按 3 个名字关键词排除）",
  );
});

it("排除关键词超过限制时提示且不重新加载", async () => {
  api.channelJobs.mockReset();
  api.channelRecent.mockReset();
  api.channelConfirm.mockReset();
  api.channelRecent.mockResolvedValue({ items: [] });
  api.channelJobs.mockResolvedValue({ items: [], total: 0, task_total: 0 });
  render(<ChannelCronMigration />);
  await waitFor(() => expect(api.channelJobs).toHaveBeenCalled());
  const callsBefore = api.channelJobs.mock.calls.length;
  fireEvent.change(screen.getByRole("textbox", { name: "排除任务名" }), {
    target: {
      value: Array.from({ length: 51 }, (_, index) => `name${index}`).join(","),
    },
  });
  fireEvent.click(screen.getByRole("button", { name: "应用排除" }));
  expect(await screen.findByText(/排除关键词过多或过长/)).toBeInTheDocument();
  expect(api.channelJobs.mock.calls.length).toBe(callsBefore);
});

it("跨租户任务合并为一个 operation，只展示一次确认并一次提交确认", async () => {
  api.channelJobs.mockReset();
  api.channelRecent.mockReset();
  api.channelConfirm.mockReset();
  api.channelJobs.mockResolvedValue({ items: [], total: 0, task_total: 0 });
  api.channelConfirm.mockResolvedValue({
    operation_id: "op-1",
    status: "running",
  });
  api.channelRecent.mockResolvedValue({
    items: [
      {
        operation_id: "op-1",
        status: "awaiting_confirmation",
        tenant_id: "alice",
        agent_id: "default",
        can_confirm: true,
        root_count: 2,
        member_count: 2,
        groups: [
          {
            job_id: "parent",
            status: "preview_ready",
            tenant_id: "alice",
            agent_id: "default",
            member_count: 1,
          },
          {
            job_id: "independent",
            status: "preview_ready",
            tenant_id: "bob",
            agent_id: "ops",
            member_count: 1,
          },
        ],
      },
    ],
  });
  render(<ChannelCronMigration />);
  expect(await screen.findByText("alice、bob")).toBeInTheDocument();
  expect(
    await screen.findByText("alice / default / parent · 可迁移 · 1 个任务"),
  ).toBeInTheDocument();
  expect(
    screen.getByText("bob / ops / independent · 可迁移 · 1 个任务"),
  ).toBeInTheDocument();
  expect(screen.getAllByRole("button", { name: "确认迁移" })).toHaveLength(1);
  fireEvent.click(screen.getByRole("button", { name: "确认迁移" }));
  await waitFor(() =>
    expect(api.channelConfirm).toHaveBeenCalledWith(
      { source_id: "bank" },
      "op-1",
    ),
  );
});
