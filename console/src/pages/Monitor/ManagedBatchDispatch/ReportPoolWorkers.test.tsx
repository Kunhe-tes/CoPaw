import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { message } from "antd";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import ReportPoolWorkers from "./ReportPoolWorkers";
import ReportPoolSkillStatsPanel from "./ReportPoolSkillStatsPanel";

const api = vi.hoisted(() => ({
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
  reportPoolWorkers: vi.fn(),
  reportPoolReports: vi.fn(),
  retryReportPool: vi.fn(),
  rerunReportPool: vi.fn(),
  skipReportPoolTask: vi.fn(),
  retryFailedReportPoolBatch: vi.fn(),
  rerunReportPoolBatch: vi.fn(),
  cancelUnfinishedReportPool: vi.fn(),
}));
vi.mock("@/api/modules/managedBatchBoard", () => ({
  managedBatchBoard: api,
}));
vi.mock("echarts-for-react", () => ({
  default: () => <div>测试容量曲线</div>,
}));

const timeRange = {
  start: "2026-12-13T00:00:00Z",
  end: "2026-12-13T03:00:00Z",
};
const range = {
  start_time: timeRange.start,
  end_time: timeRange.end,
};

const emptyReports = {
  items: [],
  total: 0,
  page: 1,
  page_size: 20,
  failure_summary: { total: 0, types: [] },
};

const capacitySnapshot = {
  id: 1,
  worker_id: "worker",
  source_id: "SRC",
  provider_id: "report_pool",
  model_id: "default",
  strategy_id: "standard",
  previous_workers: 1,
  baseline_workers: 2,
  min_workers: 1,
  max_workers: 4,
  effective_workers: 2,
  pending_count: 1,
  claimed_count: 0,
  running_count: 0,
  success_count: 0,
  failure_count: 0,
  error_rate: 0,
  matched_rule: null,
  avg_latency_ms: 0,
  decision_reason: "baseline",
  created_at: "2026-12-13T01:00:00Z",
};

it("按排队量降序展示技能，按名称筛选，并在确认后重试范围内全部技能", async () => {
  api.reportPoolSkillStats.mockResolvedValue({
    skill_stats: [
      { skill_id: "SK1", queued: 2, failed: 1 },
      { skill_id: "SK2", queued: 13, failed: 1 },
    ],
    skill_names: { SK1: "经营方案", SK2: "客户报告" },
  });
  render(<ReportPoolSkillStatsPanel source="SRC" {...timeRange} refresh={0} />);
  await screen.findByRole("button", { name: "客户报告" });
  const panel = screen
    .getByRole("heading", { name: "按技能统计" })
    .closest("article")!;
  const rows = within(panel).getAllByRole("row");
  expect(rows[1]).toHaveTextContent("客户报告");
  expect(rows[2]).toHaveTextContent("经营方案");
  fireEvent.change(
    within(panel).getByRole("textbox", { name: "筛选技能名称" }),
    {
      target: { value: "经营" },
    },
  );
  expect(within(panel).queryByRole("button", { name: "客户报告" })).toBeNull();
  expect(within(panel).getByRole("button", { name: "经营方案" })).toBeVisible();
  fireEvent.click(
    within(panel).getByRole("button", { name: "重试所有失败任务" }),
  );
  const confirm = await screen.findByRole("button", { name: "确认重试" });
  expect(api.retryFailedReportPoolBatch).not.toHaveBeenCalled();
  fireEvent.click(confirm);
  await waitFor(() =>
    expect(api.retryFailedReportPoolBatch).toHaveBeenCalledWith("SRC", {
      sourceId: "SRC",
      scope: "source",
      startTime: timeRange.start,
      endTime: timeRange.end,
    }),
  );
  await waitFor(() =>
    expect(api.reportPoolSkillStats).toHaveBeenCalledTimes(2),
  );
}, 15000);

it("按技能统计支持二次确认后一键清理渠道范围内全部排队任务", async () => {
  api.reportPoolSkillStats.mockResolvedValue({
    skill_stats: [
      { skill_id: "SK1", queued: 0 },
      { skill_id: "SK2", queued: 3 },
    ],
    skill_names: { SK1: "经营方案", SK2: "客户报告" },
  });
  render(<ReportPoolSkillStatsPanel source="SRC" {...timeRange} refresh={0} />);

  await screen.findByRole("button", { name: "客户报告" });
  const panel = screen
    .getByRole("heading", { name: "按技能统计" })
    .closest("article")!;
  fireEvent.change(
    within(panel).getByRole("textbox", { name: "筛选技能名称" }),
    { target: { value: "经营" } },
  );
  expect(within(panel).queryByRole("button", { name: "客户报告" })).toBeNull();

  const clearButton = within(panel).getByRole("button", {
    name: "一键清理所有排队任务",
  });
  expect(clearButton).toBeEnabled();
  fireEvent.click(clearButton);
  const confirm = await screen.findByRole("button", { name: "确认清理" });
  expect(api.cancelUnfinishedReportPool).not.toHaveBeenCalled();
  fireEvent.click(confirm);

  await waitFor(() =>
    expect(api.cancelUnfinishedReportPool).toHaveBeenCalledWith("SRC", {
      sourceId: "SRC",
      scope: "source",
      startTime: timeRange.start,
      endTime: timeRange.end,
    }),
  );
  await waitFor(() =>
    expect(api.reportPoolSkillStats).toHaveBeenCalledTimes(2),
  );
}, 15000);

it("没有排队任务时禁用一键清理按钮", async () => {
  api.reportPoolSkillStats.mockResolvedValue({
    skill_stats: [{ skill_id: "SK1", queued: 0, in_progress: 1 }],
    skill_names: { SK1: "经营方案" },
  });
  render(<ReportPoolSkillStatsPanel source="SRC" {...timeRange} refresh={0} />);

  await screen.findByRole("button", { name: "经营方案" });
  const clearButton = screen.getByRole("button", {
    name: "一键清理所有排队任务",
  });
  expect(clearButton).toBeDisabled();
  expect(api.cancelUnfinishedReportPool).not.toHaveBeenCalled();
}, 15000);

beforeEach(() => {
  api.reportPoolSkillStats.mockResolvedValue({
    source_id: "SRC",
    skill_stats: [
      {
        skill_id: "SK1",
        queued: 21,
        in_progress: 0,
        success: 3,
        failed: 4,
        skipped: 2,
      },
    ],
    skill_names: { SK1: "经营方案" },
    skills: ["SK1"],
  });
  api.reportPoolPauseStatus.mockResolvedValue({
    source_id: "SRC",
    all_paused: false,
    skill_paused: false,
    paused: false,
  });
  api.setReportPoolPaused.mockImplementation(async (_source, body) => ({
    source_id: "SRC",
    all_paused: !body.skillId && body.paused,
    skill_paused: body.skillId ? body.paused : false,
    paused: body.paused,
  }));
  api.reportPoolOccupants.mockResolvedValue({
    source_id: "SRC",
    occupants: [],
    total: 0,
    page: 1,
    page_size: 20,
    skills: ["SK1"],
    skill_names: { SK1: "经营方案" },
  });
  api.reportPoolCapacity.mockResolvedValue({
    source_id: "SRC",
    current_capacity: null,
    capacity_events: [],
    capacity_events_total: 0,
    capacity_page: 1,
    capacity_page_size: 8,
  });
  api.reportPoolWorkerHistory.mockResolvedValue({
    source_id: "SRC",
    capacity_events: [],
  });
  api.reportPoolSkillReports.mockResolvedValue(emptyReports);
  api.reportPoolJobReports.mockResolvedValue(emptyReports);
  api.reportPoolReportHistory.mockResolvedValue({ items: [] });
  api.retryReportPool.mockResolvedValue({ queued: 1, skipped: 0, reasons: {} });
  api.rerunReportPool.mockResolvedValue({ queued: 1, skipped: 0, reasons: {} });
  api.skipReportPoolTask.mockResolvedValue({ skipped: 1, reasons: {} });
  api.retryFailedReportPoolBatch.mockResolvedValue({
    queued: 1,
    skipped: 0,
    reasons: {},
  });
  api.rerunReportPoolBatch.mockResolvedValue({
    queued: 1,
    skipped: 0,
    reasons: {},
  });
  api.cancelUnfinishedReportPool.mockResolvedValue({
    cancelled: 1,
    skipped: 0,
    reasons: {},
  });
});

afterEach(() => {
  cleanup();
  message.destroy();
  vi.clearAllMocks();
});

it("三张表首次进入各自独立加载，主任务统计固定展示且不请求接口", async () => {
  render(<ReportPoolWorkers source="SRC" refresh={0} {...timeRange} />);

  await waitFor(() => {
    expect(api.reportPoolSkillStats).toHaveBeenCalledWith(
      "SRC",
      range,
      expect.any(AbortSignal),
    );
    expect(api.reportPoolOccupants).toHaveBeenCalledWith(
      "SRC",
      { skillId: undefined, page: 1, page_size: 20 },
      expect.any(AbortSignal),
    );
    expect(api.reportPoolCapacity).toHaveBeenCalledWith(
      "SRC",
      { ...range, page: 1, page_size: 8 },
      expect.any(AbortSignal),
    );
  });
  expect(api.reportPoolJobStats).not.toHaveBeenCalled();
  expect(api.reportPoolWorkers).not.toHaveBeenCalled();
  expect(api.reportPoolReports).not.toHaveBeenCalled();

  const skillCard = screen
    .getByRole("heading", { name: "按技能统计" })
    .closest("article")!;
  await within(skillCard).findByText("经营方案");
  expect(
    within(skillCard).getByTitle("成功数 / 失败数 / 总数"),
  ).toHaveTextContent("3/4/7");
  expect(
    within(skillCard).getByRole("columnheader", { name: "已完成" }),
  ).toBeInTheDocument();

  const jobCard = screen
    .getByRole("heading", { name: "按任务统计" })
    .closest("article")!;
  await within(jobCard).findByText("主任务统计待接口接入");
  expect(jobCard).toHaveTextContent("主任务统计待接口接入");
  expect(
    within(jobCard).getByRole("columnheader", { name: "已跳过" }),
  ).toBeInTheDocument();
  expect(await screen.findByText("暂无报告池容量记录")).toBeInTheDocument();

  fireEvent.click(screen.getByRole("button", { name: /刷新技能统计/ }));
  await waitFor(() =>
    expect(api.reportPoolSkillStats).toHaveBeenCalledTimes(2),
  );
  await within(skillCard).findByText("经营方案");
  expect(api.reportPoolJobStats).not.toHaveBeenCalled();
  expect(api.reportPoolOccupants).toHaveBeenCalledTimes(1);
  expect(api.reportPoolCapacity).toHaveBeenCalledTimes(1);

  fireEvent.click(screen.getByRole("button", { name: /刷新主任务统计/ }));
  await within(jobCard).findByText("主任务统计待接口接入");
  expect(api.reportPoolJobStats).not.toHaveBeenCalled();
  expect(api.reportPoolSkillStats).toHaveBeenCalledTimes(2);
  expect(api.reportPoolOccupants).toHaveBeenCalledTimes(1);
  expect(api.reportPoolCapacity).toHaveBeenCalledTimes(1);

  fireEvent.click(screen.getByRole("button", { name: "刷新占用" }));
  await waitFor(() => expect(api.reportPoolOccupants).toHaveBeenCalledTimes(2));
  await screen.findByText("暂无派发或执行中的报告");
  expect(api.reportPoolSkillStats).toHaveBeenCalledTimes(2);
  expect(api.reportPoolJobStats).not.toHaveBeenCalled();
  expect(api.reportPoolCapacity).toHaveBeenCalledTimes(1);
  expect(screen.queryByRole("button", { name: /刷新报告池变动/ })).toBeNull();
}, 30000);

it("时间范围变化只重载统计与容量，技能筛选与分页只影响占用", async () => {
  api.reportPoolOccupants.mockResolvedValue({
    source_id: "SRC",
    occupants: [],
    total: 25,
    page: 1,
    page_size: 20,
    skills: ["SK1", "SK2"],
    skill_names: { SK1: "经营方案", SK2: "技能二" },
  });
  const { rerender } = render(
    <ReportPoolWorkers source="SRC" refresh={0} {...timeRange} />,
  );
  await screen.findByText("主任务统计待接口接入");
  await screen.findByText("经营方案");

  const nextRange = {
    start: "2026-12-14T00:00:00Z",
    end: "2026-12-14T03:00:00Z",
  };
  rerender(<ReportPoolWorkers source="SRC" refresh={0} {...nextRange} />);
  await waitFor(() => {
    expect(api.reportPoolSkillStats).toHaveBeenLastCalledWith(
      "SRC",
      { start_time: nextRange.start, end_time: nextRange.end },
      expect.any(AbortSignal),
    );
    expect(api.reportPoolCapacity).toHaveBeenLastCalledWith(
      "SRC",
      {
        start_time: nextRange.start,
        end_time: nextRange.end,
        page: 1,
        page_size: 8,
      },
      expect.any(AbortSignal),
    );
  });
  expect(api.reportPoolSkillStats).toHaveBeenCalledTimes(2);
  expect(api.reportPoolJobStats).not.toHaveBeenCalled();
  expect(api.reportPoolCapacity).toHaveBeenCalledTimes(2);
  // 占用不依赖时间范围，不因区间变化重新请求
  expect(api.reportPoolOccupants).toHaveBeenCalledTimes(1);

  fireEvent.mouseDown(screen.getByRole("combobox", { name: "技能" }));
  fireEvent.click(await screen.findByText("技能二", { exact: true }));
  await waitFor(() =>
    expect(api.reportPoolOccupants).toHaveBeenLastCalledWith(
      "SRC",
      { skillId: "SK2", page: 1, page_size: 20 },
      expect.any(AbortSignal),
    ),
  );
  expect(api.reportPoolSkillStats).toHaveBeenCalledTimes(2);
  expect(api.reportPoolJobStats).not.toHaveBeenCalled();
  expect(api.reportPoolCapacity).toHaveBeenCalledTimes(2);

  fireEvent.click(await screen.findByTitle("2"));
  await waitFor(() =>
    expect(api.reportPoolOccupants).toHaveBeenLastCalledWith(
      "SRC",
      { skillId: "SK2", page: 2, page_size: 20 },
      expect.any(AbortSignal),
    ),
  );
  fireEvent.click(await screen.findByRole("button", { name: "刷新占用" }));
  await waitFor(() =>
    expect(api.reportPoolOccupants).toHaveBeenLastCalledWith(
      "SRC",
      { skillId: "SK2", page: 1, page_size: 20 },
      expect.any(AbortSignal),
    ),
  );
  expect(api.reportPoolSkillStats).toHaveBeenCalledTimes(2);
  expect(api.reportPoolJobStats).not.toHaveBeenCalled();
  expect(api.reportPoolCapacity).toHaveBeenCalledTimes(2);
}, 30000);

it("切换渠道时三张表分别按新渠道重新加载，主任务统计固定展示", async () => {
  const { rerender } = render(
    <ReportPoolWorkers source="SRC" refresh={0} {...timeRange} />,
  );
  await screen.findByText("主任务统计待接口接入");
  await screen.findByText("经营方案");

  rerender(<ReportPoolWorkers source="SRC2" refresh={0} {...timeRange} />);
  await waitFor(() => {
    expect(api.reportPoolSkillStats).toHaveBeenLastCalledWith(
      "SRC2",
      range,
      expect.any(AbortSignal),
    );
    expect(api.reportPoolOccupants).toHaveBeenLastCalledWith(
      "SRC2",
      { skillId: undefined, page: 1, page_size: 20 },
      expect.any(AbortSignal),
    );
    expect(api.reportPoolCapacity).toHaveBeenLastCalledWith(
      "SRC2",
      { ...range, page: 1, page_size: 8 },
      expect.any(AbortSignal),
    );
  });
  expect(api.reportPoolSkillStats).toHaveBeenCalledTimes(2);
  expect(api.reportPoolJobStats).not.toHaveBeenCalled();
  expect(api.reportPoolOccupants).toHaveBeenCalledTimes(2);
  expect(api.reportPoolCapacity).toHaveBeenCalledTimes(2);
}, 30000);

it("技能统计打开对应维度详情，主任务统计固定展示不请求详情", async () => {
  render(<ReportPoolWorkers source="SRC" refresh={0} {...timeRange} />);
  const skillButton = await screen.findByRole("button", { name: "经营方案" });
  fireEvent.click(skillButton);
  await waitFor(() =>
    expect(api.reportPoolSkillReports).toHaveBeenCalledWith(
      "SRC",
      expect.objectContaining({
        skillId: "SK1",
        startTime: timeRange.start,
        endTime: timeRange.end,
        sortBy: "finished_at",
        sortOrder: "desc",
        page: 1,
        pageSize: 20,
      }),
      expect.any(AbortSignal),
    ),
  );
  expect(await screen.findByText("经营方案 · 报告任务")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Close" }));
  await waitFor(() =>
    expect(screen.queryByText("经营方案 · 报告任务")).toBeNull(),
  );

  expect(await screen.findByText("主任务统计待接口接入")).toBeInTheDocument();
  expect(api.reportPoolJobReports).not.toHaveBeenCalled();
  expect(api.reportPoolJobStats).not.toHaveBeenCalled();
  expect(api.reportPoolSkillStats).toHaveBeenCalledTimes(1);
  expect(api.reportPoolOccupants).toHaveBeenCalledTimes(1);
  expect(api.reportPoolCapacity).toHaveBeenCalledTimes(1);
}, 30000);

it("按技能统计列表标识已暂停技能", async () => {
  api.reportPoolSkillStats.mockResolvedValue({
    source_id: "SRC",
    skill_stats: [
      {
        skill_id: "SK1",
        queued: 1,
        in_progress: 0,
        success: 0,
        failed: 0,
        skipped: 0,
        paused: true,
      },
      {
        skill_id: "SK2",
        queued: 0,
        in_progress: 0,
        success: 1,
        failed: 0,
        skipped: 0,
        paused: false,
      },
    ],
    skill_names: { SK1: "经营方案", SK2: "技能二" },
    skills: ["SK1", "SK2"],
  });
  render(<ReportPoolWorkers source="SRC" refresh={0} {...timeRange} />);
  const pausedRow = (
    await screen.findByRole("button", { name: "经营方案" })
  ).closest("tr")!;
  expect(within(pausedRow).getByText("已暂停")).toBeInTheDocument();
  const activeRow = screen
    .getByRole("button", { name: "技能二" })
    .closest("tr")!;
  expect(within(activeRow).queryByText("已暂停")).toBeNull();
}, 20000);

it("技能详情暂停按钮提供二次确认并可恢复该技能", async () => {
  let skillPaused = false;
  api.reportPoolPauseStatus.mockImplementation(async (_source, skillId) => ({
    source_id: "SRC",
    all_paused: false,
    skill_paused: Boolean(skillId) && skillPaused,
    paused: Boolean(skillId) && skillPaused,
  }));
  api.setReportPoolPaused.mockImplementation(async (_source, body) => {
    skillPaused = body.paused;
    return {
      source_id: "SRC",
      all_paused: false,
      skill_paused: true,
      paused: body.paused,
    };
  });
  render(<ReportPoolWorkers source="SRC" refresh={0} {...timeRange} />);
  fireEvent.click(await screen.findByRole("button", { name: "经营方案" }));
  const pause = (await screen.findByText("暂停该技能")).closest("button")!;
  await waitFor(() => expect(pause).not.toHaveClass("ant-btn-loading"));
  expect(pause).toHaveClass("ant-btn-dangerous");
  fireEvent.click(pause);
  expect(
    await screen.findByText("暂停技能「经营方案」下的所有个人报告？"),
  ).toBeInTheDocument();
  expect(api.setReportPoolPaused).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "确认暂停" }));
  await waitFor(() =>
    expect(api.setReportPoolPaused).toHaveBeenCalledWith("SRC", {
      sourceId: "SRC",
      paused: true,
      skillId: "SK1",
    }),
  );
  fireEvent.click(await screen.findByRole("button", { name: "恢复该技能" }));
  await waitFor(() =>
    expect(api.setReportPoolPaused).toHaveBeenLastCalledWith("SRC", {
      sourceId: "SRC",
      paused: false,
      skillId: "SK1",
    }),
  );
}, 30000);

it("占用表展示真实子任务ID，重试入口查询历史接口并高亮占用尝试", async () => {
  api.reportPoolOccupants.mockResolvedValue({
    source_id: "SRC",
    occupants: [
      {
        id: 201,
        task_id: "SUB-201",
        sap_id: "SAP1",
        source_id: "SRC",
        job_id: "JOB1",
        trace_id: "TR1",
        skill_id: "SK1",
        custuid: "C001",
        cust_name: "张*",
        status: "running",
        retry_kind: "auto",
        attempt: 2,
        attempt_index: 2,
        retry_count: 1,
        job_level: 3,
        enqueue_time: "2026-12-13T01:00:00Z",
        not_before_at: null,
        started_at: "2026-12-13T01:01:00Z",
      },
      {
        id: 202,
        task_id: null,
        sap_id: "SAP2",
        source_id: "SRC",
        job_id: "JOB2",
        trace_id: "TR2",
        skill_id: "SK1",
        custuid: "C002",
        cust_name: null,
        status: "dispatching",
        retry_kind: "auto",
        attempt: 1,
        attempt_index: 1,
        job_level: 1,
        enqueue_time: "2026-12-13T01:02:00Z",
        not_before_at: null,
        started_at: null,
      },
      {
        id: 204,
        sap_id: "SAP2",
        source_id: "SRC",
        job_id: "JOB2",
        trace_id: "TR2",
        skill_id: "SK1",
        custuid: "C004",
        status: "running",
        retry_kind: "rerun",
        attempt: 2,
        attempt_index: 2,
        retry_count: 0,
      },
    ],
    total: 3,
    page: 1,
    page_size: 20,
    skills: ["SK1"],
    skill_names: { SK1: "经营方案" },
  });
  api.reportPoolReportHistory.mockResolvedValue({
    items: [
      {
        report_task_id: 203,
        enqueue_id: 12,
        task_id: "SUB-203",
        attempt: 3,
        attempt_index: 3,
        retry_kind: "auto",
        status: "running",
        error_type: null,
        error_reason: null,
        error_source: null,
        started_at: "2026-12-13 09:03:00",
        finished_at: null,
        report_url: null,
      },
      {
        report_task_id: 201,
        enqueue_id: 12,
        task_id: "SUB-201",
        attempt: 2,
        attempt_index: 2,
        retry_kind: "auto",
        status: "failed",
        error_type: "Prompt",
        error_reason: "占用尝试失败",
        error_source: "subtask",
        started_at: "2026-12-13 09:01:00",
        finished_at: "2026-12-13 09:02:00",
        report_url: null,
      },
      {
        report_task_id: 200,
        enqueue_id: 12,
        task_id: "SUB-200",
        attempt: 1,
        attempt_index: 1,
        retry_kind: null,
        status: "failed",
        error_type: "API",
        error_reason: "首次失败",
        error_source: "subtask",
        started_at: "2026-12-13 09:00:00",
        finished_at: "2026-12-13 09:00:10",
        report_url: null,
      },
    ],
  });
  render(<ReportPoolWorkers source="SRC" refresh={0} {...timeRange} />);

  expect(
    await screen.findByRole("columnheader", { name: "子任务ID" }),
  ).toBeInTheDocument();
  const row1 = (await screen.findByText("SUB-201")).closest("tr")!;
  expect(row1).toHaveTextContent("SAP1");
  expect(row1).toHaveTextContent("经营方案");
  expect(within(row1).getByText("进行中")).toBeInTheDocument();
  const row2 = screen.getByText("C002").closest("tr")!;
  expect(within(row2).getByText("—")).toBeInTheDocument();
  expect(within(row2).queryByRole("button", { name: /重试/ })).toBeNull();
  const rerun = within(screen.getByText("C004").closest("tr")!);
  expect(rerun.queryByRole("button", { name: /重试/ })).toBeNull();
  expect(rerun.getByRole("button", { name: "重跑" })).toHaveAttribute(
    "aria-haspopup",
    "dialog",
  );

  fireEvent.click(within(row1).getByRole("button", { name: "重试1" }));
  await waitFor(() =>
    expect(api.reportPoolReportHistory).toHaveBeenCalledWith(
      "SRC",
      {
        sapId: "SAP1",
        traceId: "TR1",
        jobId: "JOB1",
        custUid: "C001",
        skillId: "SK1",
      },
      expect.any(AbortSignal),
    ),
  );
  expect(api.reportPoolReports).not.toHaveBeenCalled();
  const historyTitle = await screen.findByText("历史请求记录 · C001");
  const dialog = historyTitle.closest(".ant-modal") as HTMLElement;
  const rows = within(dialog).getAllByRole("row").slice(1);
  expect(rows).toHaveLength(3);
  expect(rows[0]).toHaveTextContent("3");
  expect(rows[0]).toHaveTextContent("当前尝试");
  expect(rows[0]).toHaveTextContent("SUB-203");
  expect(rows[1]).toHaveTextContent("2");
  expect(rows[1]).toHaveTextContent("占用尝试");
  expect(rows[1]).toHaveTextContent("占用尝试失败");
  expect(rows[1].className).toMatch(/historyRowHighlight/);
  expect(rows[2]).toHaveTextContent("首次");
  expect(rows[2]).toHaveTextContent("首次失败");
  expect(screen.queryByText(/当前尝试已变化/)).toBeNull();
}, 30000);

it("报告池变动独立分页并保留运行趋势弹窗", async () => {
  api.reportPoolCapacity.mockResolvedValue({
    source_id: "SRC",
    current_capacity: capacitySnapshot,
    capacity_events: [],
    capacity_events_total: 9,
    capacity_page: 1,
    capacity_page_size: 8,
  });
  api.reportPoolWorkerHistory.mockResolvedValue({
    source_id: "SRC",
    capacity_events: [
      { ...capacitySnapshot, id: 2, created_at: "2026-12-13T02:00:00Z" },
    ],
  });
  render(<ReportPoolWorkers source="SRC" refresh={0} {...timeRange} />);
  expect(await screen.findByText("2 / 4")).toBeInTheDocument();
  expect(screen.getByText("区间内调整记录（9 条）")).toBeInTheDocument();

  fireEvent.click(
    within(screen.getByLabelText("报告池容量历史分页")).getByTitle("2"),
  );
  await waitFor(() =>
    expect(api.reportPoolCapacity).toHaveBeenLastCalledWith(
      "SRC",
      { ...range, page: 2, page_size: 8 },
      expect.any(AbortSignal),
    ),
  );
  expect(api.reportPoolSkillStats).toHaveBeenCalledTimes(1);
  expect(api.reportPoolJobStats).not.toHaveBeenCalled();
  expect(api.reportPoolOccupants).toHaveBeenCalledTimes(1);
  expect(screen.queryByRole("button", { name: "运行趋势" })).toBeNull();

  fireEvent.click(
    await screen.findByRole("button", { name: "查看个人报告池运行趋势" }),
  );
  expect(await screen.findByText("个人报告池 · 运行趋势")).toBeInTheDocument();
  expect(await screen.findByText("测试容量曲线")).toBeInTheDocument();
  expect(api.reportPoolWorkerHistory).toHaveBeenCalledWith(
    "SRC",
    expect.objectContaining({ start_time: timeRange.start }),
    expect.any(AbortSignal),
  );
}, 30000);

it("技能统计空态与占用、容量空态独立展示", async () => {
  api.reportPoolSkillStats.mockResolvedValue({
    source_id: "SRC",
    skill_stats: [],
    skill_names: {},
    skills: [],
  });
  render(<ReportPoolWorkers source="SRC" refresh={0} {...timeRange} />);
  expect(await screen.findByText("暂无报告池容量记录")).toBeInTheDocument();
  expect(await screen.findByText("暂无派发或执行中的报告")).toBeInTheDocument();
  const emptySummaryTexts = await screen.findAllByText("暂无报告任务记录");
  expect(emptySummaryTexts).toHaveLength(1);
  expect(await screen.findByText("主任务统计待接口接入")).toBeInTheDocument();
  expect(api.reportPoolJobStats).not.toHaveBeenCalled();
}, 20000);

it("单表失败不影响其他表并可独立重试恢复；加载态有明确状态", async () => {
  api.reportPoolSkillStats.mockRejectedValueOnce(new Error("stats down"));
  render(<ReportPoolWorkers source="SRC" refresh={0} {...timeRange} />);
  expect(await screen.findByText("按技能统计加载失败")).toBeInTheDocument();
  expect(await screen.findByText("主任务统计待接口接入")).toBeInTheDocument();
  expect(await screen.findByText("暂无报告池容量记录")).toBeInTheDocument();
  expect(await screen.findByText("暂无派发或执行中的报告")).toBeInTheDocument();
  expect(api.reportPoolJobStats).not.toHaveBeenCalled();

  const skillCard = screen
    .getByRole("heading", { name: "按技能统计" })
    .closest("article")!;
  fireEvent.click(within(skillCard).getByRole("button", { name: "重试查询" }));
  expect(await within(skillCard).findByText("经营方案")).toBeInTheDocument();
  expect(api.reportPoolSkillStats).toHaveBeenCalledTimes(2);
  expect(api.reportPoolJobStats).not.toHaveBeenCalled();
  expect(api.reportPoolOccupants).toHaveBeenCalledTimes(1);
  expect(api.reportPoolCapacity).toHaveBeenCalledTimes(1);
}, 30000);

it("首次加载时占用与容量展示加载中状态", async () => {
  api.reportPoolOccupants.mockReturnValue(new Promise(() => {}));
  api.reportPoolCapacity.mockReturnValue(new Promise(() => {}));
  render(<ReportPoolWorkers source="SRC" refresh={0} {...timeRange} />);
  expect(await screen.findByText("正在加载报告池占用")).toBeInTheDocument();
  expect(screen.getByText("正在加载报告池变动")).toBeInTheDocument();
  expect(
    screen.getByRole("heading", { name: "按技能统计" }),
  ).toBeInTheDocument();
  expect(
    screen.getByRole("heading", { name: "按任务统计" }),
  ).toBeInTheDocument();
}, 20000);
