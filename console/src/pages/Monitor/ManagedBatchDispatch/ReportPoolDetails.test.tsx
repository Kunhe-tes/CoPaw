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
import ReportPoolDetails from "./ReportPoolDetails";
import ReportPoolSkillTasks from "./ReportPoolSkillTasks";

const api = vi.hoisted(() => ({
  reportPoolReports: vi.fn(),
  reportPoolSkillReports: vi.fn(),
  reportPoolReportHistory: vi.fn(),
  reportPoolPauseStatus: vi.fn(),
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

const start = "2026-12-15T00:00:00Z";
const end = "2026-12-15T23:59:59Z";

const report = (overrides: Record<string, unknown> = {}) => ({
  report_task_id: 101,
  enqueue_id: 12,
  task_id: "sub-101",
  sap_id: "SAP1",
  trace_id: "TR1",
  job_id: "JOB1",
  main_job_id: "MAIN1",
  custuid: "C001",
  cust_nm: "张*",
  skill_id: "SK1",
  skill_name: "财富周报",
  job_level: 2,
  status: "failed",
  attempt: 1,
  attempt_index: 1,
  retry_count: 0,
  rerun_count: 0,
  retryable: true,
  rerunnable: false,
  skippable: false,
  error_type: "Prompt",
  error_reason: "模型错误",
  error_source: "subtask",
  enqueue_time: "2026-12-15 10:00:00",
  not_before_at: null,
  started_at: "2026-12-15 10:01:00",
  finished_at: "2026-12-15 10:02:00",
  report_url: null,
  history: [],
  ...overrides,
});

const reportsResponse = (items = [report()]) => ({
  items,
  total: items.length,
  page: 1,
  page_size: 20,
  failure_summary: {
    total: 1,
    types: [{ type: "Prompt", label: "Prompt", count: 1 }],
  },
});

beforeEach(() => {
  api.reportPoolReports.mockResolvedValue(reportsResponse());
  api.reportPoolSkillReports.mockResolvedValue(reportsResponse());
  api.reportPoolReportHistory.mockResolvedValue({ items: [] });
  api.reportPoolPauseStatus.mockResolvedValue({
    all_paused: false,
    skill_paused: false,
    paused: false,
  });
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

it("客户经理维度批量操作与单条重试使用成员作用域身份", async () => {
  render(
    <ReportPoolDetails
      source="RMASSIST"
      sapId="SAP1"
      traceId="TR1"
      jobId="JOB1"
      onClose={() => {}}
    />,
  );
  await screen.findByText("sub-101");
  expect(api.reportPoolReports).toHaveBeenCalledWith(
    "RMASSIST",
    expect.objectContaining({
      sapId: "SAP1",
      traceId: "TR1",
      jobId: "JOB1",
      sortBy: "finished_at",
      sortOrder: "desc",
      page: 1,
      pageSize: 20,
    }),
    expect.any(AbortSignal),
  );
  expect(
    screen.getByRole("columnheader", { name: "客户UID" }),
  ).toBeInTheDocument();
  expect(
    screen.queryByRole("columnheader", { name: "客户经理UID" }),
  ).toBeNull();

  fireEvent.click(screen.getByRole("button", { name: "重试所有失败报告" }));
  fireEvent.click(await screen.findByRole("button", { name: "确认重试" }));
  await waitFor(() =>
    expect(api.retryFailedReportPoolBatch).toHaveBeenCalledWith("RMASSIST", {
      sourceId: "RMASSIST",
      scope: "member",
      sapId: "SAP1",
      traceId: "TR1",
      jobId: "JOB1",
    }),
  );
  expect(await screen.findByText("重试已排队 1 条，跳过 0 条")).toBeVisible();

  fireEvent.click(screen.getByRole("button", { name: "重跑所有已完成报告" }));
  fireEvent.click(await screen.findByRole("button", { name: "确认重跑" }));
  await waitFor(() =>
    expect(api.rerunReportPoolBatch).toHaveBeenCalledWith("RMASSIST", {
      sourceId: "RMASSIST",
      scope: "member",
      sapId: "SAP1",
      traceId: "TR1",
      jobId: "JOB1",
    }),
  );

  fireEvent.click(screen.getByRole("button", { name: "取消所有未完成报告" }));
  fireEvent.click(await screen.findByRole("button", { name: "确认取消" }));
  await waitFor(() =>
    expect(api.cancelUnfinishedReportPool).toHaveBeenCalledWith("RMASSIST", {
      sourceId: "RMASSIST",
      scope: "member",
      sapId: "SAP1",
      traceId: "TR1",
      jobId: "JOB1",
    }),
  );

  const row = (await screen.findByText("sub-101")).closest("tr")!;
  fireEvent.click(within(row).getByRole("button", { name: "重试" }));
  await waitFor(() =>
    expect(api.retryReportPool).toHaveBeenCalledWith("RMASSIST", {
      sourceId: "RMASSIST",
      sapId: "SAP1",
      traceId: "TR1",
      jobId: "JOB1",
      custUid: "C001",
      skillId: "SK1",
      expectedReportTaskId: 101,
      confirmedReportTaskId: undefined,
    }),
  );
}, 30000);

it("技能维度详情按技能与时间范围查询，批量操作替换旧的跳过全部排队按钮", async () => {
  const onSkipped = vi.fn();
  render(
    <ReportPoolSkillTasks
      source="RMASSIST"
      skillId="SK1"
      skillName="财富周报"
      start={start}
      end={end}
      onClose={() => {}}
      onSkipped={onSkipped}
    />,
  );
  await screen.findByText("sub-101");
  expect(api.reportPoolSkillReports).toHaveBeenCalledWith(
    "RMASSIST",
    expect.objectContaining({
      skillId: "SK1",
      startTime: start,
      endTime: end,
      sortBy: "finished_at",
      sortOrder: "desc",
      page: 1,
      pageSize: 20,
    }),
    expect.any(AbortSignal),
  );
  expect(
    screen.getByRole("columnheader", { name: "客户经理UID" }),
  ).toBeInTheDocument();
  expect(screen.queryByText("跳过全部排队任务")).toBeNull();

  fireEvent.click(screen.getByRole("button", { name: "重跑所有已完成报告" }));
  fireEvent.click(await screen.findByRole("button", { name: "确认重跑" }));
  await waitFor(() =>
    expect(api.rerunReportPoolBatch).toHaveBeenCalledWith("RMASSIST", {
      sourceId: "RMASSIST",
      scope: "skill",
      skillId: "SK1",
      startTime: start,
      endTime: end,
    }),
  );
  expect(onSkipped).toHaveBeenCalled();

  const row = (await screen.findByText("sub-101")).closest("tr")!;
  expect(
    within(row).getByRole("button", { name: "查看历史（重试 0 次）" }),
  ).toBeInTheDocument();
  fireEvent.click(within(row).getByRole("button", { name: "历史" }));
  await waitFor(() =>
    expect(api.reportPoolReportHistory).toHaveBeenCalledWith(
      "RMASSIST",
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
  expect(await screen.findByText("历史请求记录 · C001")).toBeInTheDocument();
}, 30000);
