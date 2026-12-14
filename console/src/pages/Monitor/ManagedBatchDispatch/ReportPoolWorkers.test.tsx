import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import ReportPoolWorkers from "./ReportPoolWorkers";

const api = vi.hoisted(() => ({
  reportPoolWorkers: vi.fn(),
  reportPoolWorkerHistory: vi.fn(),
  reportPoolSkillTasks: vi.fn(),
}));
vi.mock("../../../api/modules/managedBatchBoard", () => ({
  managedBatchBoard: api,
}));
vi.mock("echarts-for-react", () => ({
  default: () => <div>测试容量曲线</div>,
}));
const timeRange = {
  start: "2026-12-13T00:00:00Z",
  end: "2026-12-13T03:00:00Z",
};
vi.mock("./WorkerPolicyPanel", () => ({
  default: () => <div>报告池策略</div>,
}));
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

it("点击技能打开任务明细并按页请求", async () => {
  api.reportPoolWorkers.mockResolvedValue({
    occupants: [],
    total: 0,
    skill_names: { SK1: "经营方案" },
    skill_stats: [
      {
        skill_id: "SK1",
        queued: 21,
        in_progress: 0,
        success: 0,
        failed: 0,
        skipped: 2,
      },
    ],
  });
  api.reportPoolSkillTasks.mockResolvedValue({ items: [], total: 21 });
  render(<ReportPoolWorkers source="SRC" refresh={0} {...timeRange} />);

  fireEvent.click(await screen.findByRole("button", { name: "经营方案" }));
  expect(await screen.findByText("经营方案 · 报告任务")).toBeInTheDocument();
  expect(api.reportPoolSkillTasks).toHaveBeenCalledWith(
    "SRC",
    "SK1",
    1,
    { start_time: timeRange.start, end_time: timeRange.end },
    expect.any(AbortSignal),
  );
  fireEvent.click(await screen.findByTitle("2"));
  await waitFor(() =>
    expect(api.reportPoolSkillTasks).toHaveBeenCalledWith(
      "SRC",
      "SK1",
      2,
      { start_time: timeRange.start, end_time: timeRange.end },
      expect.any(AbortSignal),
    ),
  );
});

it("展示报告池占用、容量调整和策略入口", async () => {
  api.reportPoolWorkers.mockResolvedValue({
    occupants: [
      {
        id: 1,
        sap_id: "SAP1",
        source_id: "SRC",
        job_id: "JOB1",
        trace_id: "TR1",
        skill_id: "SK1",
        custuid: "C1",
        cust_name: "张*",
        status: "running",
        retry_kind: "auto",
        attempt: 1,
        enqueue_time: "2026-12-13T01:00:00Z",
        not_before_at: null,
        started_at: null,
      },
    ],
    total: 1,
    page: 1,
    page_size: 20,
    current_capacity: {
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
    },
    capacity_events: [],
    capacity_events_total: 0,
    capacity_page: 1,
    capacity_page_size: 20,
    policy: {
      source_id: "SRC",
      provider_id: "report_pool",
      model_id: "default",
    },
    skills: ["SK1"],
    skill_names: { SK1: "经营方案" },
    skill_stats: [
      { skill_id: "SK1", queued: 1, in_progress: 2, success: 3, failed: 4 },
    ],
  });

  render(<ReportPoolWorkers source="SRC" refresh={0} {...timeRange} />);

  expect(await screen.findByText("当前报告池占用（1）")).toBeVisible();
  expect(screen.getByText("张*")).toBeVisible();
  expect(screen.getByText("执行中")).toBeVisible();
  expect(screen.getByText("2 / 4")).toBeVisible();
  expect(screen.getByText("报告池策略")).toBeVisible();
  expect(screen.getAllByText("经营方案").length).toBeGreaterThan(0);
  expect(screen.getByRole("columnheader", { name: "已结束" })).toBeVisible();
  expect(screen.getByRole("cell", { name: "7" })).toBeVisible();
  expect(api.reportPoolWorkerHistory).not.toHaveBeenCalled();
  api.reportPoolWorkerHistory.mockResolvedValue({
    source_id: "SRC",
    capacity_events: [
      {
        id: 1,
        provider_id: "report_pool",
        model_id: "default",
        created_at: "2026-12-13T01:00:00Z",
      },
    ],
  });
  expect(screen.queryByRole("button", { name: "运行趋势" })).toBeNull();
  fireEvent.click(
    screen.getByRole("button", { name: "查看个人报告池运行趋势" }),
  );
  expect(await screen.findByText("个人报告池 · 运行趋势")).toBeInTheDocument();
  expect(await screen.findByText("测试容量曲线")).toBeInTheDocument();
  expect(api.reportPoolWorkerHistory).toHaveBeenCalledWith(
    "SRC",
    expect.objectContaining({ start_time: timeRange.start }),
    expect.any(AbortSignal),
  );
});

it("空结果隐藏分页，刷新后重新加载占用", async () => {
  api.reportPoolWorkers.mockResolvedValue({
    occupants: [],
    total: 0,
    skills: [],
  });
  render(<ReportPoolWorkers source="SRC" refresh={0} {...timeRange} />);

  expect(await screen.findByText("暂无派发或执行中的报告")).toBeVisible();
  expect(screen.queryByLabelText("个人报告池占用分页")).toBeNull();

  fireEvent.click(screen.getByRole("button", { name: "刷新占用" }));
  await waitFor(() => expect(api.reportPoolWorkers).toHaveBeenCalledTimes(2));
  expect(await screen.findByText("暂无派发或执行中的报告")).toBeVisible();
});
