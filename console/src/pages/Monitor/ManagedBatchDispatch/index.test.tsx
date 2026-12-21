import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { CronDispatchCapacityItem } from "@/api/modules/monitor";
import ManagedBatchDispatchPage from "./index";
import WorkerTrendDialog from "./WorkerTrendDialog";

const api = vi.hoisted(() => ({
  batches: vi.fn(),
  tempBatches: vi.fn(),
  tempControl: vi.fn(),
  detail: vi.fn(),
  workers: vi.fn(),
  workerPolicy: vi.fn(),
  reportPoolWorkers: vi.fn(),
  reportPoolSkillStats: vi.fn(),
  reportPoolJobStats: vi.fn(),
  reportPoolOccupants: vi.fn(),
  reportPoolCapacity: vi.fn(),
  reportPoolWorkerHistory: vi.fn(),
  reportPoolSkillReports: vi.fn(),
  reportPoolJobReports: vi.fn(),
  reportPoolReportHistory: vi.fn(),
  reportPoolPauseStatus: vi.fn(),
  setReportPoolPaused: vi.fn(),
  workerOccupants: vi.fn(),
  attemptSubtasks: vi.fn(),
  previewWorkerCleanup: vi.fn(),
  cleanupWorkers: vi.fn(),
  workerTrends: vi.fn(),
  failureSummary: vi.fn(),
  failures: vi.fn(),
  follow: vi.fn(),
  setWorkerRatio: vi.fn(),
}));
const context = vi.hoisted(() => ({
  source: "bank",
  userId: "manager",
  manager: true,
  isSuperManager: false,
}));
const chartOptions = vi.hoisted(() => vi.fn());
const request = vi.hoisted(() => vi.fn());
vi.mock("../../../api/request", () => ({ request }));
vi.mock("../../../api/modules/managedBatchBoard", () => ({
  managedBatchBoard: api,
}));
vi.mock("../../../stores/iframeStore", () => ({
  useIframeStore: (selector: (state: typeof context) => unknown) =>
    selector(context),
}));
vi.mock("echarts-for-react", () => ({
  default: ({ option }: { option: unknown }) => {
    chartOptions(option);
    return <div>测试容量曲线</div>;
  },
}));
beforeEach(() => {
  vi.clearAllMocks();
  api.workerPolicy.mockRejectedValue(new Error("worker_policy_not_found"));
  api.workerOccupants.mockResolvedValue({
    total: 0,
    page: 1,
    page_size: 10,
    sampled_at: "2026-11-12T01:00:00Z",
    items: [],
  });
  context.manager = true;
  context.source = "bank";
  api.batches.mockResolvedValue({
    items: [],
    total: 0,
    stats: {
      total_batches: 0,
      total_members: 0,
      done_members: 0,
      failed_members: 0,
      running_batches: 0,
    },
  });
  api.workers.mockResolvedValue({
    source_id: "bank",
    policies: [],
    current_capacity: [],
    capacity_events: [],
    capacity_events_next_cursor: null,
  });
  api.reportPoolSkillStats.mockResolvedValue({
    source_id: "RMASSIST",
    skill_stats: [],
    skill_names: {},
    skills: [],
  });
  api.reportPoolPauseStatus.mockResolvedValue({
    source_id: "RMASSIST",
    all_paused: false,
    skill_paused: null,
    paused: false,
  });
  api.setReportPoolPaused.mockImplementation(async (_source, body) => ({
    source_id: "RMASSIST",
    all_paused: !body.skillId && body.paused,
    skill_paused: body.skillId ? body.paused : null,
    paused: body.paused,
  }));
  api.reportPoolOccupants.mockResolvedValue({
    source_id: "RMASSIST",
    occupants: [],
    total: 0,
    page: 1,
    page_size: 20,
    skills: [],
    skill_names: {},
  });
  api.reportPoolCapacity.mockResolvedValue({
    source_id: "RMASSIST",
    current_capacity: null,
    capacity_events: [],
    capacity_events_total: 0,
    capacity_page: 1,
    capacity_page_size: 8,
  });
  api.reportPoolWorkerHistory.mockResolvedValue({
    source_id: "RMASSIST",
    capacity_events: [],
  });
  api.reportPoolSkillReports.mockResolvedValue({
    items: [],
    total: 0,
    page: 1,
    page_size: 20,
    failure_summary: { total: 0, types: [] },
  });
  api.reportPoolJobReports.mockResolvedValue({
    items: [],
    total: 0,
    page: 1,
    page_size: 20,
    failure_summary: { total: 0, types: [] },
  });
  api.reportPoolReportHistory.mockResolvedValue({ items: [] });
});
afterEach(cleanup);

it("RMASSIST 渠道默认展示个人报告池，主任务统计固定展示不请求接口", async () => {
  context.source = "RMASSIST";
  api.reportPoolSkillStats.mockResolvedValue({
    source_id: "RMASSIST",
    skill_stats: [
      {
        skill_id: "SK1",
        queued: 2,
        in_progress: 1,
        success: 3,
        failed: 4,
        skipped: 0,
      },
    ],
    skill_names: { SK1: "经营方案" },
    skills: ["SK1"],
  });
  render(<ManagedBatchDispatchPage />);
  expect(await screen.findByText("报告池变动")).toBeVisible();
  expect(screen.getByText("客户列表池")).toBeVisible();
  expect(screen.queryByText("模型池")).toBeNull();
  expect(screen.queryByText(/每份报告取最新尝试/)).toBeNull();
  expect(await screen.findByText("主任务统计待接口接入")).toBeVisible();
  expect(await screen.findByText("经营方案")).toBeVisible();
  await waitFor(() => {
    expect(api.reportPoolSkillStats).toHaveBeenCalledWith(
      "RMASSIST",
      {
        start_time: expect.any(String),
        end_time: expect.any(String),
      },
      expect.any(AbortSignal),
    );
    expect(api.reportPoolOccupants).toHaveBeenCalledWith(
      "RMASSIST",
      { skillId: undefined, page: 1, page_size: 20 },
      expect.any(AbortSignal),
    );
    expect(api.reportPoolCapacity).toHaveBeenCalledWith(
      "RMASSIST",
      {
        start_time: expect.any(String),
        end_time: expect.any(String),
        page: 1,
        page_size: 8,
      },
      expect.any(AbortSignal),
    );
  });
  expect(api.reportPoolJobStats).not.toHaveBeenCalled();
  expect(api.reportPoolWorkers).not.toHaveBeenCalled();
}, 20000);

it("按技能统计卡片的刷新按钮旁提供一键暂停和恢复", async () => {
  context.source = "RMASSIST";
  let allPaused = false;
  api.reportPoolPauseStatus.mockImplementation(async () => ({
    source_id: "RMASSIST",
    all_paused: allPaused,
    skill_paused: null,
    paused: allPaused,
  }));
  api.setReportPoolPaused.mockImplementation(async (_source, body) => {
    allPaused = body.paused;
    return {
      source_id: "RMASSIST",
      all_paused: allPaused,
      skill_paused: null,
      paused: allPaused,
    };
  });
  render(<ManagedBatchDispatchPage />);
  const pause = (await screen.findByText("一键暂停")).closest("button")!;
  await waitFor(() => expect(pause).not.toHaveClass("ant-btn-loading"));
  expect(pause).toHaveClass("ant-btn-dangerous");
  const header = screen.getByRole("heading", { name: "按技能统计" })
    .parentElement!;
  expect(header).toContainElement(pause);
  expect(within(header).getByText("刷新技能统计")).toBeVisible();
  fireEvent.click(pause);
  expect(await screen.findByText("一键暂停所有个人报告？")).toBeInTheDocument();
  expect(api.setReportPoolPaused).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "确认暂停" }));
  await waitFor(() =>
    expect(api.setReportPoolPaused).toHaveBeenCalledWith("RMASSIST", {
      sourceId: "RMASSIST",
      paused: true,
    }),
  );
  fireEvent.click(
    await screen.findByRole("button", { name: "恢复所有个人报告" }),
  );
  await waitFor(() =>
    expect(api.setReportPoolPaused).toHaveBeenLastCalledWith("RMASSIST", {
      sourceId: "RMASSIST",
      paused: false,
    }),
  );
}, 30000);

it("临时任务批次可以点击并加载详情", async () => {
  const first = {
    batch_id: "first",
    job_id: "job-1",
    job_name: "第一批临时任务",
    origin: "temp_queue",
    status: "running",
    completion_rate: 0,
  };
  const second = {
    ...first,
    batch_id: "second",
    job_id: "job-2",
    job_name: "第二批临时任务",
  };
  api.tempBatches.mockResolvedValue({ items: [first, second], total: 2 });
  api.tempControl.mockResolvedValue(null);
  api.detail.mockImplementation(async (_source, id: string) => ({
    batch: id === second.batch_id ? second : first,
    members: [],
    member_total: 0,
    events: [],
    event_total: 0,
  }));
  render(<ManagedBatchDispatchPage />);
  fireEvent.click(screen.getByText("临时任务", { exact: true }));
  const row = await screen.findByRole("button", {
    name: /第二批临时任务.*job-2/,
  });
  expect(row).toBeEnabled();
  fireEvent.click(row);
  await waitFor(() =>
    expect(api.detail.mock.lastCall?.[1]).toBe(second.batch_id),
  );
}, 30000);

it("模型池趋势只画容量快照，且不请求累计指标", async () => {
  const capacity = {
    id: 1,
    provider_id: "p",
    model_id: "m",
    effective_workers: 4,
    max_workers: 8,
    claimed_count: 1,
    running_count: 2,
    pending_count: 5,
  };
  api.workers.mockImplementation(
    async (_source, { start_time }: { start_time: string }) => ({
      source_id: "bank",
      policies: [],
      current_capacity: [capacity],
      capacity_events: [{ ...capacity, created_at: start_time }],
    }),
  );
  render(<ManagedBatchDispatchPage />);
  fireEvent.click(
    await screen.findByRole("button", {
      name: "查看 p / m 的 Worker 调整过程",
    }),
  );
  const dialog = await screen.findByRole("dialog");
  expect(await within(dialog).findByText("测试容量曲线")).toBeInTheDocument();
  const option = chartOptions.mock.lastCall?.[0] as {
    xAxis: { max: number }[];
    series: { name: string }[];
  };
  expect(option.series.map((series) => series.name)).toEqual([
    "有效 Worker",
    "占用 Worker",
    "待运行任务（采样）",
  ]);
  expect(option.xAxis).toHaveLength(2);
  expect(option.xAxis[0].max).toBeLessThanOrEqual(Date.now());
  expect(api.workerTrends).not.toHaveBeenCalled();
}, 30000);

it("整个时间区间在未来时不请求趋势接口", async () => {
  const now = Date.now();
  render(
    <WorkerTrendDialog
      pool={{ provider_id: "p", model_id: "m" } as CronDispatchCapacityItem}
      history={[]}
      scope={{
        source: "bank",
        start: new Date(now + 3_600_000).toISOString(),
        end: new Date(now + 7_200_000).toISOString(),
        refresh: 0,
      }}
      onClose={() => {}}
    />,
  );
  expect(
    await screen.findByText("当前时间范围内暂无趋势记录"),
  ).toBeInTheDocument();
  expect(api.workerTrends).not.toHaveBeenCalled();
});

it("看板顶部不按子任务状态筛选", async () => {
  api.failureSummary.mockResolvedValue({
    total: 0,
    groups: [],
    queried_at: "2026-11-20T03:00:00Z",
  });
  render(<ManagedBatchDispatchPage />);
  const summary = await screen.findByRole("button", {
    name: /查看失败类型及详情/,
  });
  expect(
    screen.queryByRole("combobox", { name: /^子任务状态$/ }),
  ).not.toBeInTheDocument();
  expect(api.batches.mock.lastCall?.[1]).not.toHaveProperty("child_status");
  fireEvent.click(summary);
  await waitFor(() => expect(api.failureSummary).toHaveBeenCalledOnce());
  expect(api.failureSummary.mock.lastCall?.[1]).not.toHaveProperty(
    "child_status",
  );
}, 30000);
it("非管理员不加载跨用户看板数据", () => {
  context.manager = false;
  render(<ManagedBatchDispatchPage />);
  expect(screen.getByText("仅管理员可访问批调度看板")).toBeTruthy();
  expect(api.batches).not.toHaveBeenCalled();
  expect(api.workers).not.toHaveBeenCalled();
  expect(api.workerOccupants).not.toHaveBeenCalled();
});

it("成员筛选传给批次清单和失败汇总，并回到第一页", async () => {
  api.batches.mockResolvedValue({
    items: [],
    total: 8,
    stats: {
      total_batches: 8,
      total_members: 0,
      done_members: 0,
      failed_members: 0,
      running_batches: 0,
    },
  });
  api.failureSummary.mockResolvedValue({
    total: 0,
    groups: [],
    queried_at: "2026-11-24T01:00:00Z",
  });
  render(<ManagedBatchDispatchPage />);
  fireEvent.click(await screen.findByTitle("2"));
  await waitFor(() =>
    expect(api.batches).toHaveBeenLastCalledWith(
      "bank",
      expect.objectContaining({ page: 2 }),
      expect.any(AbortSignal),
    ),
  );
  const filter = screen.getByRole("combobox", { name: "可执行成员" });
  fireEvent.mouseDown(filter);
  fireEvent.click(await screen.findByText("有可执行成员", { exact: true }));
  await waitFor(() =>
    expect(api.batches).toHaveBeenLastCalledWith(
      "bank",
      expect.objectContaining({ has_members: true, page: 1 }),
      expect.any(AbortSignal),
    ),
  );
  fireEvent.mouseDown(filter);
  fireEvent.click(await screen.findByText("无可执行成员", { exact: true }));
  await waitFor(() =>
    expect(api.batches).toHaveBeenLastCalledWith(
      "bank",
      expect.objectContaining({ has_members: false, page: 1 }),
      expect.any(AbortSignal),
    ),
  );
  fireEvent.click(
    await screen.findByRole("button", { name: /查看失败类型及详情/ }),
  );
  await waitFor(() =>
    expect(api.failureSummary).toHaveBeenCalledWith(
      "bank",
      expect.objectContaining({ has_members: false }),
      expect.any(AbortSignal),
    ),
  );
}, 30000);

it("当前 Worker 占用独立查询并展示任务明细", async () => {
  api.workerOccupants.mockResolvedValue({
    total: 1,
    page: 1,
    page_size: 10,
    sampled_at: "2026-11-12T01:00:00Z",
    items: [
      {
        id: "managed:one",
        provider_id: "provider",
        model_id: "model",
        tenant_id: "80074361",
        tenant_name: "测试人员",
        job_id: "worker-job",
        job_name: "日报定时任务",
        started_at: null,
        status: "waiting_subtasks",
        execution_type: "daily_failure_retry",
        subtask_attempt_id: "one",
      },
    ],
  });
  api.attemptSubtasks.mockResolvedValue({ total: 0, items: [] });
  render(<ManagedBatchDispatchPage />);
  expect(
    await screen.findByRole("heading", { name: "当前 Worker 占用（1）" }),
  ).toBeVisible();
  expect(screen.getByText("测试人员")).toBeInTheDocument();
  expect(screen.getByText("80074361")).toBeInTheDocument();
  expect(screen.getByText("日报定时任务")).toBeInTheDocument();
  expect(screen.getByText("worker-job")).toBeInTheDocument();
  expect(screen.getByText("尚未开始")).toBeInTheDocument();
  expect(screen.getByText("整点补跑")).toBeInTheDocument();
  const subtasks = screen.getByRole("button", {
    name: "查看 测试人员 的占用子任务",
  });
  expect(subtasks).toHaveTextContent("等待子任务");
  fireEvent.click(subtasks);
  expect(await screen.findByText("暂无子任务记录")).toBeInTheDocument();
  expect(api.attemptSubtasks).toHaveBeenCalledWith(
    { source: "bank", occupantId: "managed:one", attemptId: "one" },
    1,
    20,
    expect.any(AbortSignal),
  );
  expect(api.workerOccupants).toHaveBeenCalledWith(
    "bank",
    { page: 1, page_size: 10 },
    expect.any(AbortSignal),
  );
}, 30000);
it("确认后只提交预览快照，并刷新占用和批次", async () => {
  api.workerOccupants.mockResolvedValue({ total: 11, items: [] });
  const targets = {
    managed: ["managed-run"],
    legacy: [{ id: "11", attempt_count: 2, batch_id: "old-batch" }],
  };
  api.previewWorkerCleanup.mockResolvedValue(targets);
  api.cleanupWorkers.mockResolvedValue({ cleared: 1, skipped: 1 });
  render(<ManagedBatchDispatchPage />);
  await screen.findByRole("heading", { name: "当前 Worker 占用（11）" });
  fireEvent.click(screen.getByRole("button", { name: "清理占用" }));
  const dialog = await screen.findByRole("dialog", {
    name: "清理 Worker 占用",
  });
  expect(
    within(dialog).getByText("本来源全部模型池，共 2 条占用。"),
  ).toBeInTheDocument();
  expect(api.previewWorkerCleanup).toHaveBeenCalledWith("bank", undefined);
  expect(api.cleanupWorkers).not.toHaveBeenCalled();
  fireEvent.click(within(dialog).getByRole("button", { name: "确认清理" }));
  expect(await screen.findByText("已清理 1 条占用，跳过 1 条")).toBeVisible();
  expect(api.cleanupWorkers).toHaveBeenCalledWith("bank", targets);
  await waitFor(() => expect(api.workerOccupants).toHaveBeenCalledTimes(2));
  expect(api.batches).toHaveBeenCalledTimes(2);
}, 30000);
it("零成员不伪造百分之百完成率，空数据没有旧接口回退", async () => {
  render(<ManagedBatchDispatchPage />);
  await waitFor(() => expect(api.batches).toHaveBeenCalled());
  const overview = screen.getByRole("region", { name: "新版批调度概览" });
  await waitFor(() =>
    expect(
      within(overview).getByText("任务完成率").parentElement?.textContent,
    ).toContain("-"),
  );
  expect(within(overview).queryByText("100%")).toBeNull();
  expect(await screen.findByText("当前范围内暂无批次")).toBeTruthy();
  expect(api.detail).not.toHaveBeenCalled();
});
it("共享容量中途失败明确标记不完整，不显示成功曲线", async () => {
  api.workers
    .mockResolvedValueOnce({
      source_id: "bank",
      policies: [],
      current_capacity: [],
      capacity_events: [],
      capacity_events_next_cursor: "next-page",
    })
    .mockRejectedValueOnce(new Error("history_unavailable"));
  render(<ManagedBatchDispatchPage />);
  expect(
    await screen.findByText("容量历史不完整：history_unavailable"),
  ).toBeTruthy();
  expect(screen.queryByText("测试容量曲线")).toBeNull();
});

it("批次列表显示父任务模型、入口暂停、成功失败及跳过数量", async () => {
  const batch = {
    batch_id: "batch",
    job_id: "parent",
    job_name: "日报",
    member_count: 4,
    done_count: 4,
    failed_count: 1,
    success_count: 2,
    skipped_count: 1,
    status: "failed",
    completion_rate: 1,
    dispatch_paused: true,
    provider_id: "provider",
    model_id: "model",
  };
  api.batches.mockResolvedValue({
    items: [batch],
    total: 1,
  });
  api.detail.mockResolvedValue({
    batch,
    members: [],
    member_total: 4,
    events: [],
    event_total: 0,
  });
  render(<ManagedBatchDispatchPage />);
  const row = await screen.findByRole("button", { name: /日报.*parent/ });
  const model = within(row).getByText("provider / model");
  expect(model.parentElement).toContainElement(within(row).getByText("parent"));
  expect(model.nextElementSibling).toBe(within(row).getByText("计划 -"));
  expect(within(row).getByText("已完成")).toBeInTheDocument();
  expect(
    within(row).getByTitle("成功数量 / 失败数量 / 总数"),
  ).toHaveTextContent("2/1/4");
  expect(within(row).queryByRole("progressbar")).toBeNull();
  expect(within(row).getByText("跳过／取消 1 个")).toBeInTheDocument();
}, 30000);

it("原始批次时间在重跑期间仍显示，等待批次的历史时间为空", async () => {
  const batch = {
    batch_id: "retrying-batch",
    job_id: "parent",
    job_name: "补跑日报",
    status: "running",
    member_count: 3,
    logical_fire_at: "2026-12-07T00:00:00",
    created_at: "2026-12-07T00:00:15",
    started_at: "2026-12-07T00:02:30",
    first_finished_at: "2026-12-07T00:30:45",
    finished_at: "2026-12-07T01:20:00",
  };
  const waiting = {
    ...batch,
    batch_id: "waiting-batch",
    job_name: "等待日报",
    status: "pending",
    started_at: null,
    first_finished_at: null,
  };
  api.batches.mockResolvedValue({
    items: [batch, waiting],
    total: 2,
    stats: {},
  });
  api.detail.mockResolvedValue({ batch, members: [], events: [] });
  render(<ManagedBatchDispatchPage />);
  const item = within(await screen.findByRole("button", { name: /补跑日报/ }));
  expect(item.queryByText(batch.batch_id)).not.toBeInTheDocument();
  const plan = item.getByText("计划 2026-12-07 00:00:00");
  expect(plan.parentElement).toContainElement(item.getByText("parent"));
  expect(plan.parentElement?.lastElementChild).toBe(plan);
  const callback = item.getByText("回调 2026-12-07 00:00:15");
  expect(callback.parentElement?.firstElementChild).toBe(callback);
  expect(item.getByText("开始 2026-12-07 00:02:30")).toBeInTheDocument();
  expect(item.getByText("首次完成 2026-12-07 00:30:45")).toBeInTheDocument();
  expect(item.getByText("结束 -")).toBeInTheDocument();
  expect(item.queryByText(/01:20:00/)).toBeNull();
  const pending = within(screen.getByRole("button", { name: /等待日报/ }));
  expect(pending.getByText("- / -")).toBeInTheDocument();
  expect(pending.getByText("开始 -")).toBeInTheDocument();
  expect(pending.getByText("首次完成 -")).toBeInTheDocument();
}, 30000);

it("等待依赖的批次只显示一个主状态，下次检查时间单独展示", async () => {
  const batch = {
    batch_id: "batch-dependency",
    job_id: "parent",
    job_name: "等数据的任务",
    status: "pending",
    dependency_status: "waiting",
    dependency_next_check_at: "2026-12-03T08:20:00Z",
    member_count: 3,
    done_count: 0,
    failed_count: 0,
    completion_rate: 0,
  };
  api.batches.mockResolvedValue({ items: [batch], total: 1, stats: {} });
  api.detail.mockResolvedValue({
    batch,
    members: [],
    member_total: 3,
    events: [],
    event_total: 0,
  });
  render(<ManagedBatchDispatchPage />);
  const row = within(
    await screen.findByRole("button", { name: /等数据的任务/ }),
  );
  expect(row.getByText("等待依赖")).toBeVisible();
  expect(row.queryByText("等待处理")).toBeNull();
  expect(row.getByTitle(/^下次检查 /)).toHaveTextContent(/下次 \d\d:\d\d:\d\d/);
  expect(row.getByTitle("成功数量 / 失败数量 / 总数")).toHaveTextContent(
    "-/0/3",
  );
  expect(row.queryByRole("progressbar")).toBeNull();
}, 30000);

it("运行中批次只提示入口暂停，不误称已入队任务暂停", async () => {
  const batch = {
    batch_id: "batch",
    job_id: "parent",
    job_name: "日报",
    member_count: 4,
    done_count: 1,
    failed_count: 0,
    success_count: 1,
    skipped_count: 0,
    status: "running",
    completion_rate: 0.25,
    dispatch_paused: true,
  };
  api.batches.mockResolvedValue({ items: [batch], total: 1, stats: {} });
  api.detail.mockResolvedValue({
    batch,
    members: [],
    member_total: 4,
    events: [],
    event_total: 0,
  });
  render(<ManagedBatchDispatchPage />);
  expect(await screen.findByText("批调度入口已暂停")).toBeInTheDocument();
  expect(screen.queryByText("后续调度已暂停")).toBeNull();
});

it("批次终态在列表展示首次完成和当前结束，详情展示当前完成", async () => {
  const batch = {
    batch_id: "batch-done",
    job_id: "parent",
    job_name: "日报",
    member_count: 2,
    done_count: 2,
    failed_count: 0,
    success_count: 2,
    skipped_count: 0,
    active_count: 0,
    waiting_count: 0,
    completion_rate: 1,
    status: "completed",
    logical_fire_at: "2026-11-25T01:00:00Z",
    physical_fire_at: "2026-11-25T00:59:00Z",
    created_at: "2026-11-25T01:00:05Z",
    first_finished_at: "2026-11-25T01:10:00Z",
    finished_at: "2026-11-25T01:20:00Z",
    dispatch_paused: false,
    batch_paused: false,
  };
  api.batches.mockResolvedValue({
    items: [batch],
    total: 1,
    stats: {
      total_batches: 1,
      total_members: 2,
      done_members: 2,
      failed_members: 0,
      running_batches: 0,
    },
  });
  api.detail.mockResolvedValue({
    batch,
    members: [],
    member_total: 0,
    events: [],
    event_total: 0,
  });
  render(<ManagedBatchDispatchPage />);
  const row = within(
    await screen.findByRole("button", { name: /日报.*parent/ }),
  );
  expect(row.getByText(/^首次完成 .*:10:00$/)).toBeInTheDocument();
  expect(row.getByText(/^结束 .*:20:00$/)).toBeInTheDocument();
  expect(await screen.findByText(/^完成 .*:20:00$/)).toBeInTheDocument();
}, 30000);

it("从任务菜单设置关注等级和 Worker 比例后刷新列表", async () => {
  const batch = {
    batch_id: "batch-ctx",
    job_id: "parent",
    job_name: "右键测试任务",
    member_count: 1,
    done_count: 1,
    failed_count: 0,
    success_count: 1,
    skipped_count: 0,
    active_count: 0,
    waiting_count: 0,
    completion_rate: 1,
    status: "completed",
    batch_follow_level: 0,
    batch_worker_ratio: 100,
    batch_worker_ratio_editable: true,
    logical_fire_at: "2026-11-25T01:00:00Z",
    physical_fire_at: "2026-11-25T00:59:00Z",
    created_at: "2026-11-25T01:00:05Z",
    finished_at: "2026-11-25T01:20:00Z",
    dispatch_paused: false,
    batch_paused: false,
  };
  api.batches.mockResolvedValue({
    items: [batch],
    total: 1,
    stats: {
      total_batches: 1,
      total_members: 1,
      done_members: 1,
      failed_members: 0,
      running_batches: 0,
    },
  });
  api.detail.mockResolvedValue({
    batch,
    members: [],
    member_total: 0,
    events: [],
    event_total: 0,
  });
  api.follow.mockResolvedValue({
    batch_id: "batch-ctx",
    batch_follow_level: 4,
  });
  render(<ManagedBatchDispatchPage />);
  // 任务名同时出现在列表行与详情标题，取可点击的列表行。
  const matches = await screen.findAllByText("右键测试任务");
  const row = matches.map((node) => node.closest("button")).find(Boolean);
  expect(row).not.toBeNull();
  fireEvent.contextMenu(row as HTMLElement);
  const menu = await screen.findByRole("menu", { name: "右键测试任务" });
  const priority = within(menu).getByRole("menuitem", { name: "设置优先级" });
  expect(within(menu).getAllByRole("menuitem")).toHaveLength(2);
  expect(screen.queryByRole("menuitem", { name: "关注 L4" })).toBeNull();
  fireEvent.mouseEnter(priority);
  expect(
    within(
      await screen.findByRole("menuitem", { name: /不关注/ }),
    ).getByLabelText("当前等级"),
  ).toBeInTheDocument();
  expect(
    within(menu).getByRole("menuitem", { name: /设置占用 Worker 比例.*100%/ }),
  ).toBeInTheDocument();
  fireEvent.click(screen.getByRole("menuitem", { name: "关注 L4" }));
  await waitFor(() =>
    expect(api.follow).toHaveBeenCalledWith("bank", "batch-ctx", 4),
  );
  await waitFor(() => expect(api.batches).toHaveBeenCalledTimes(2));
  api.setWorkerRatio.mockResolvedValue({
    batch_id: "batch-ctx",
    batch_worker_ratio: 37,
  });
  const refreshedNames = await screen.findAllByText("右键测试任务");
  const refreshedRow = refreshedNames
    .map((node) => node.closest("button"))
    .find(Boolean);
  fireEvent.keyDown(refreshedRow as HTMLElement, {
    key: "F10",
    shiftKey: true,
  });
  fireEvent.click(
    await screen.findByRole("menuitem", { name: /设置占用 Worker 比例/ }),
  );
  const input = await screen.findByLabelText("最大占用 Worker 比例");
  expect(input).toHaveValue("100");
  fireEvent.change(input, { target: { value: "37" } });
  fireEvent.click(screen.getByRole("button", { name: "保存比例" }));
  await waitFor(() =>
    expect(api.setWorkerRatio).toHaveBeenCalledWith("bank", "batch-ctx", 37),
  );
  await waitFor(() => expect(api.batches).toHaveBeenCalledTimes(3));
}, 20000);

it.each([false, true])(
  "从任务菜单重新调度整批（已有活跃批次 %s）",
  async (active) => {
    const batch = {
      batch_id: "historical-batch",
      tenant_id: "parent-tenant",
      source_id: "bank",
      agent_id: "parent-agent",
      job_id: "parent-job",
      job_name: "测试整批重新调度",
      member_count: 1,
      done_count: 1,
      failed_count: 0,
      active_count: 0,
      waiting_count: 0,
      status: "completed",
    };
    api.batches.mockResolvedValue({ items: [batch], total: 1 });
    api.detail.mockResolvedValue({
      batch,
      members: [],
      member_total: 0,
      events: [],
      event_total: 0,
    });
    if (active) {
      request.mockRejectedValueOnce({
        data: {
          detail: {
            code: "cron_batch_already_active",
            batch_id: "active-batch",
          },
        },
      });
    } else {
      request.mockResolvedValueOnce({
        batch_id: "new-batch",
        enqueued_intents: 3,
      });
    }
    render(<ManagedBatchDispatchPage />);
    fireEvent.contextMenu(
      await screen.findByRole("button", {
        name: /测试整批重新调度.*parent-job/,
      }),
    );
    fireEvent.click(await screen.findByRole("menuitem", { name: "重新调度" }));
    const dialog = await screen.findByRole("dialog");
    expect(request).not.toHaveBeenCalled();
    fireEvent.click(within(dialog).getByRole("button", { name: "重新调度" }));
    await waitFor(() => expect(request).toHaveBeenCalledOnce());
    expect(request).toHaveBeenCalledWith("/scheduler/external/cron/batch/run", {
      method: "POST",
      headers: {
        "X-User-Id": "manager",
        "X-Tenant-Id": "parent-tenant",
        "X-Source-Id": "bank",
        "X-Agent-Id": "parent-agent",
        "X-Scope-Id": "parent-tenant-bank",
      },
      body: JSON.stringify({ jobId: "parent-job" }),
    });
    if (active) {
      expect(
        await screen.findByText(/已有未结束批次.*active-batch/),
      ).toBeInTheDocument();
      expect(api.batches).toHaveBeenCalledOnce();
    } else {
      expect(
        await screen.findByText("整批运行已受理，已登记 3 条执行"),
      ).toBeInTheDocument();
      await waitFor(() => expect(api.batches).toHaveBeenCalledTimes(2));
    }
  },
  30000,
);

it("旧版抢占状态不改变批次右键菜单", async () => {
  const batch = {
    batch_id: "priority-batch",
    job_id: "parent",
    job_name: "优先任务",
    member_count: 4,
    done_count: 1,
    failed_count: 0,
    batch_follow_level: 3,
    status: "running",
    completion_rate: 0.25,
    worker_preempted: true,
  };
  api.batches.mockResolvedValue({ items: [batch], total: 1 });
  api.detail.mockResolvedValue({
    batch,
    members: [],
    member_total: 0,
    events: [],
    event_total: 0,
  });
  render(<ManagedBatchDispatchPage />);
  fireEvent.contextMenu(
    await screen.findByRole("button", { name: /优先任务.*parent/ }),
  );
  expect(
    await screen.findByRole("menuitem", { name: "设置优先级" }),
  ).toBeInTheDocument();
  expect(screen.queryByRole("menuitem", { name: "抢占所有资源" })).toBeNull();
  expect(screen.queryByText("抢占已开启", { exact: true })).toBeNull();
}, 20000);

it("有关注等级时在任务名下方展示星星图标", async () => {
  const batch = {
    batch_id: "batch-stars",
    job_id: "parent",
    job_name: "星标测试任务",
    member_count: 1,
    done_count: 1,
    failed_count: 0,
    success_count: 1,
    skipped_count: 0,
    active_count: 0,
    waiting_count: 0,
    completion_rate: 1,
    status: "completed",
    batch_follow_level: 3,
    batch_worker_ratio: 37,
    batch_worker_ratio_editable: false,
    logical_fire_at: "2026-11-25T01:00:00Z",
    physical_fire_at: "2026-11-25T00:59:00Z",
    created_at: "2026-11-25T01:00:05Z",
    finished_at: "2026-11-25T01:20:00Z",
    dispatch_paused: false,
    batch_paused: false,
  };
  api.batches.mockResolvedValue({
    items: [batch],
    total: 1,
    stats: {
      total_batches: 1,
      total_members: 1,
      done_members: 1,
      failed_members: 0,
      running_batches: 0,
    },
  });
  api.detail.mockResolvedValue({
    batch,
    members: [],
    member_total: 0,
    events: [],
    event_total: 0,
  });
  render(<ManagedBatchDispatchPage />);
  const stars = await screen.findByLabelText("关注等级 3");
  expect(stars.querySelectorAll("svg")).toHaveLength(3);
  expect(
    within(stars.closest("button") as HTMLElement).getByText("37%"),
  ).toBeInTheDocument();
  // 等级不再出现在状态/进度列。
  expect(
    within(stars.closest("button") as HTMLElement).queryByText("关注 L3"),
  ).toBeNull();
});

it("按关注等级筛选批次", async () => {
  api.batches.mockResolvedValue({
    items: [],
    total: 0,
    stats: {
      total_batches: 0,
      total_members: 0,
      done_members: 0,
      failed_members: 0,
      running_batches: 0,
    },
  });
  render(<ManagedBatchDispatchPage />);
  await waitFor(() => expect(api.batches).toHaveBeenCalled());
  const lastFilters = () =>
    api.batches.mock.lastCall?.[1] as Record<string, unknown>;
  const pick = async (label: string) => {
    fireEvent.mouseDown(screen.getByRole("combobox", { name: "关注等级筛选" }));
    fireEvent.click(await screen.findByText(label, { exact: true }));
  };

  await pick("已关注");
  await waitFor(() => expect(lastFilters().follow_min).toBe(1));
  expect(lastFilters().follow_max).toBeUndefined();

  await pick("未关注");
  await waitFor(() => expect(lastFilters().follow_max).toBe(0));
  expect(lastFilters().follow_min).toBeUndefined();

  await pick("关注 L3");
  await waitFor(() => expect(lastFilters().follow_min).toBe(3));
  expect(lastFilters().follow_max).toBe(3);
}, 30000);
