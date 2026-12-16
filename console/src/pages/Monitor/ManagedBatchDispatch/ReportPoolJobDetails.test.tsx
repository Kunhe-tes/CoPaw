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
import ReportPoolJobDetails from "./ReportPoolJobDetails";

const api = vi.hoisted(() => ({
  reportPoolJobReports: vi.fn(),
  reportPoolReportHistory: vi.fn(),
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
  job_level: 3,
  status: "failed",
  attempt: 2,
  attempt_index: 2,
  retry_count: 1,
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

const reportsResponse = (
  items = [report()],
  overrides: Record<string, unknown> = {},
) => ({
  items,
  total: items.length,
  page: 1,
  page_size: 20,
  failure_summary: {
    total: 1,
    types: [{ type: "Prompt", label: "Prompt", count: 1 }],
  },
  ...overrides,
});

const renderDetails = (onClose = vi.fn()) =>
  render(
    <ReportPoolJobDetails
      source="SRC"
      mainJobId="MAIN1"
      start={start}
      end={end}
      onClose={onClose}
    />,
  );

beforeEach(() => {
  api.reportPoolJobReports.mockResolvedValue(reportsResponse());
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

it("主任务维度加载统一列表、列与失败摘要", async () => {
  api.reportPoolJobReports.mockResolvedValue(
    reportsResponse(
      [
        report({
          report_task_id: 101,
          custuid: "C001",
          task_id: "sub-101",
          status: "failed",
        }),
        report({
          report_task_id: 102,
          custuid: "C002",
          task_id: null,
          sap_id: "SAP2",
          status: "success",
          error_type: null,
          error_reason: null,
          rerunnable: true,
          retry_count: 2,
          rerun_count: 1,
        }),
      ],
      {
        total: 2,
        failure_summary: {
          total: 3,
          types: [
            { type: "API", label: "API", count: 2 },
            { type: null, label: "未记录类型", count: 1 },
          ],
        },
      },
    ),
  );
  renderDetails();

  await waitFor(() =>
    expect(api.reportPoolJobReports).toHaveBeenCalledWith(
      "SRC",
      expect.objectContaining({
        mainJobId: "MAIN1",
        startTime: start,
        endTime: end,
        sortBy: "finished_at",
        sortOrder: "desc",
        page: 1,
        pageSize: 20,
      }),
      expect.any(AbortSignal),
    ),
  );
  expect(await screen.findByText("主任务报告 · MAIN1")).toBeInTheDocument();
  for (const title of [
    "客户UID",
    "客户经理UID",
    "技能",
    "子任务ID",
    "入队优先级",
    "重试 / 重跑",
    "状态",
    "开始时间",
    "结束时间",
    "操作",
  ]) {
    expect(
      screen.getByRole("columnheader", { name: title }),
    ).toBeInTheDocument();
  }
  expect(await screen.findByText("sub-101")).toBeInTheDocument();
  expect(screen.getAllByText("财富周报").length).toBeGreaterThan(0);
  expect(screen.getAllByText("SAP2").length).toBeGreaterThan(0);
  expect(screen.getByText("失败类型：API 2、未记录类型 1")).toBeInTheDocument();
  expect(screen.getAllByText("2026-12-15 10:01:00").length).toBeGreaterThan(0);
  // 失败状态可聚焦查看失败类型与详情
  const failedStatus = screen.getByLabelText(
    "已失败，失败类型：Prompt；失败详情：模型错误",
  );
  expect(failedStatus).toHaveAttribute("tabindex", "0");
}, 30000);

it("服务端筛选、双向时间排序与分页参数随交互更新", async () => {
  api.reportPoolJobReports.mockResolvedValue(
    reportsResponse(
      [
        report({
          report_task_id: 1,
          status: "queued",
          error_type: null,
          error_reason: null,
          task_id: "sub-1",
        }),
      ],
      { total: 45, failure_summary: { total: 0, types: [] } },
    ),
  );
  renderDetails();
  await waitFor(() =>
    expect(api.reportPoolJobReports).toHaveBeenCalledTimes(1),
  );
  const lastQuery = () =>
    api.reportPoolJobReports.mock.lastCall?.[1] as Record<string, unknown>;

  fireEvent.mouseDown(screen.getByRole("combobox", { name: "按状态筛选报告" }));
  fireEvent.click(await screen.findByText("进行中", { exact: true }));
  await waitFor(() => {
    expect(lastQuery()).toEqual(
      expect.objectContaining({
        status: "in_progress",
        page: 1,
        sortBy: "finished_at",
        sortOrder: "desc",
      }),
    );
  });

  fireEvent.change(screen.getByLabelText("按客户UID筛选报告"), {
    target: { value: "C001" },
  });
  await waitFor(
    () => {
      expect(lastQuery()).toEqual(
        expect.objectContaining({
          custUid: "C001",
          status: "in_progress",
          page: 1,
        }),
      );
    },
    { timeout: 2000 },
  );

  fireEvent.click(screen.getByRole("columnheader", { name: /开始时间/ }));
  await waitFor(() => {
    expect(lastQuery()).toEqual(
      expect.objectContaining({
        sortBy: "started_at",
        sortOrder: "asc",
        page: 1,
      }),
    );
  });
  fireEvent.click(screen.getByRole("columnheader", { name: /开始时间/ }));
  await waitFor(() => {
    expect(lastQuery()).toEqual(
      expect.objectContaining({
        sortBy: "started_at",
        sortOrder: "desc",
        page: 1,
      }),
    );
  });
  fireEvent.click(screen.getByRole("columnheader", { name: /结束时间/ }));
  await waitFor(() => {
    expect(lastQuery()).toEqual(
      expect.objectContaining({
        sortBy: "finished_at",
        sortOrder: "asc",
        page: 1,
      }),
    );
  });

  fireEvent.click(await screen.findByTitle("2"));
  await waitFor(() => {
    expect(lastQuery()).toEqual(
      expect.objectContaining({
        sortBy: "finished_at",
        sortOrder: "asc",
        page: 2,
      }),
    );
  });

  // 筛选变化回到第一页
  fireEvent.mouseDown(screen.getByRole("combobox", { name: "按状态筛选报告" }));
  fireEvent.click(await screen.findByText("已完成", { exact: true }));
  await waitFor(() => {
    expect(lastQuery()).toEqual(
      expect.objectContaining({
        status: "success",
        page: 1,
      }),
    );
  });
}, 30000);

it("单条重试（含核实确认）、重跑与跳过调用真实接口并刷新列表与摘要", async () => {
  const successRow = report({
    report_task_id: 1,
    custuid: "C001",
    sap_id: "SAP1",
    trace_id: "TR1",
    job_id: "JOB1",
    task_id: "sub-1",
    status: "success",
    error_type: null,
    error_reason: null,
    rerunnable: true,
    report_url: "https://reports.example.com/1",
    retry_count: 0,
  });
  const failedRow = report({
    report_task_id: 2,
    custuid: "C002",
    sap_id: "SAP2",
    trace_id: "TR2",
    job_id: "JOB2",
    task_id: "sub-2",
    status: "failed",
    error_type: "API",
    error_reason: "接口失败",
  });
  const unknownRow = report({
    report_task_id: 3,
    custuid: "C003",
    sap_id: "SAP3",
    trace_id: "TR3",
    job_id: "JOB3",
    task_id: "sub-3",
    status: "failed",
    error_type: "report_dispatch_outcome_unknown",
    error_reason: "派发结果未知",
  });
  const queuedRow = report({
    report_task_id: 4,
    custuid: "C004",
    sap_id: "SAP4",
    trace_id: "TR4",
    job_id: "JOB4",
    task_id: "sub-4",
    status: "queued",
    error_type: null,
    error_reason: null,
    retryable: false,
    skippable: true,
    attempt: 1,
    attempt_index: 1,
    retry_count: 0,
  });
  api.reportPoolJobReports
    .mockResolvedValueOnce(
      reportsResponse([successRow, failedRow, unknownRow, queuedRow], {
        total: 4,
        failure_summary: {
          total: 2,
          types: [{ type: "API", label: "API", count: 2 }],
        },
      }),
    )
    .mockResolvedValue(
      reportsResponse([successRow, failedRow, unknownRow, queuedRow], {
        total: 4,
        failure_summary: {
          total: 1,
          types: [{ type: "API", label: "API", count: 1 }],
        },
      }),
    );
  api.retryReportPool
    .mockResolvedValueOnce({ queued: 1, skipped: 0, reasons: {} })
    .mockResolvedValueOnce({
      queued: 1,
      skipped: 1,
      reasons: { attempt_in_progress: 1 },
    });
  renderDetails();

  await screen.findByText("失败类型：API 2");
  const failedTr = screen.getByText("C002").closest("tr")!;
  fireEvent.click(within(failedTr).getByRole("button", { name: "重试" }));
  await waitFor(() =>
    expect(api.retryReportPool).toHaveBeenCalledWith("SRC", {
      sourceId: "SRC",
      sapId: "SAP2",
      traceId: "TR2",
      jobId: "JOB2",
      custUid: "C002",
      skillId: "SK1",
      expectedReportTaskId: 2,
      confirmedReportTaskId: undefined,
    }),
  );
  expect(
    await screen.findByText("重试已排队 1 条，跳过 0 条"),
  ).toBeInTheDocument();
  await waitFor(() =>
    expect(api.reportPoolJobReports).toHaveBeenCalledTimes(2),
  );
  expect(await screen.findByText("失败类型：API 1")).toBeInTheDocument();

  const unknownTr = screen.getByText("C003").closest("tr")!;
  fireEvent.click(
    within(unknownTr).getByRole("button", { name: "核实后重试" }),
  );
  fireEvent.click(await screen.findByRole("button", { name: "确认重试" }));
  await waitFor(() =>
    expect(api.retryReportPool).toHaveBeenLastCalledWith("SRC", {
      sourceId: "SRC",
      sapId: "SAP3",
      traceId: "TR3",
      jobId: "JOB3",
      custUid: "C003",
      skillId: "SK1",
      expectedReportTaskId: 3,
      confirmedReportTaskId: 3,
    }),
  );
  expect(
    await screen.findByText("重试已排队 1 条，跳过 1 条（在途执行中 1）"),
  ).toBeInTheDocument();

  const successTr = screen.getByText("C001").closest("tr")!;
  expect(
    within(successTr).getByRole("link", { name: "打开报告" }),
  ).toHaveAttribute("href", "https://reports.example.com/1");
  fireEvent.click(within(successTr).getByRole("button", { name: "重跑" }));
  await waitFor(() =>
    expect(api.rerunReportPool).toHaveBeenCalledWith("SRC", {
      sourceId: "SRC",
      sapId: "SAP1",
      traceId: "TR1",
      jobId: "JOB1",
      custUid: "C001",
      skillId: "SK1",
      expectedReportTaskId: 1,
    }),
  );
  expect(
    await screen.findByText("重跑已排队 1 条，跳过 0 条"),
  ).toBeInTheDocument();

  const queuedTr = screen.getByText("C004").closest("tr")!;
  fireEvent.click(within(queuedTr).getByRole("button", { name: "跳过" }));
  await waitFor(() =>
    expect(api.skipReportPoolTask).toHaveBeenCalledWith("SRC", {
      sourceId: "SRC",
      reportTaskId: 4,
    }),
  );
  expect(await screen.findByText("已跳过 1 条")).toBeInTheDocument();
}, 30000);

it("批量操作按主任务范围提交并提示排队/取消与跳过原因", async () => {
  api.reportPoolJobReports.mockResolvedValue(reportsResponse());
  api.retryFailedReportPoolBatch.mockResolvedValue({
    queued: 2,
    skipped: 1,
    reasons: { dispatch_outcome_confirmation_required: 1 },
  });
  api.rerunReportPoolBatch.mockResolvedValue({
    queued: 3,
    skipped: 2,
    reasons: { latest_not_completed: 2 },
  });
  api.cancelUnfinishedReportPool.mockResolvedValue({
    cancelled: 2,
    skipped: 3,
    reasons: { in_flight_not_cancellable: 3 },
  });
  renderDetails();
  await screen.findByText("失败类型：Prompt 1");

  fireEvent.click(screen.getByRole("button", { name: "重试所有失败报告" }));
  expect(
    await screen.findByText(
      /覆盖当前渠道、所选主任务与时间范围内的全部失败报告/,
    ),
  ).toBeInTheDocument();
  expect(screen.getByText(/不受列表筛选与分页影响/)).toBeInTheDocument();
  fireEvent.click(await screen.findByRole("button", { name: "确认重试" }));
  await waitFor(() =>
    expect(api.retryFailedReportPoolBatch).toHaveBeenCalledWith("SRC", {
      sourceId: "SRC",
      scope: "job",
      mainJobId: "MAIN1",
      startTime: start,
      endTime: end,
    }),
  );
  expect(
    await screen.findByText(
      "重试已排队 2 条，跳过 1 条（受理结果未知需核实 1）",
    ),
  ).toBeInTheDocument();

  fireEvent.click(screen.getByRole("button", { name: "重跑所有已完成报告" }));
  expect(
    await screen.findByText(
      /覆盖当前渠道、所选主任务与时间范围内的全部已完成报告/,
    ),
  ).toBeInTheDocument();
  fireEvent.click(await screen.findByRole("button", { name: "确认重跑" }));
  await waitFor(() =>
    expect(api.rerunReportPoolBatch).toHaveBeenCalledWith("SRC", {
      sourceId: "SRC",
      scope: "job",
      mainJobId: "MAIN1",
      startTime: start,
      endTime: end,
    }),
  );
  expect(
    await screen.findByText("重跑已排队 3 条，跳过 2 条（最新状态未完成 2）"),
  ).toBeInTheDocument();

  fireEvent.click(screen.getByRole("button", { name: "取消所有未完成报告" }));
  expect(
    await screen.findByText(
      /仅排队中的报告会被取消；派发中\/执行中的报告不撤销/,
    ),
  ).toBeInTheDocument();
  fireEvent.click(await screen.findByRole("button", { name: "确认取消" }));
  await waitFor(() =>
    expect(api.cancelUnfinishedReportPool).toHaveBeenCalledWith("SRC", {
      sourceId: "SRC",
      scope: "job",
      mainJobId: "MAIN1",
      startTime: start,
      endTime: end,
    }),
  );
  expect(
    await screen.findByText(
      "已取消 2 条，跳过 3 条（派发中或执行中不可撤销 3）",
    ),
  ).toBeInTheDocument();
}, 30000);

it("历史弹窗查询历史接口展示全部尝试（新→旧）并标记当前尝试", async () => {
  api.reportPoolJobReports.mockResolvedValue(
    reportsResponse([
      report({
        report_task_id: 104,
        custuid: "C001",
        task_id: "sub-104",
        status: "success",
        report_url: "https://reports.example.com/104",
        attempt: 4,
        attempt_index: 4,
        retry_count: 2,
        rerun_count: 1,
        error_type: null,
        error_reason: null,
      }),
    ]),
  );
  api.reportPoolReportHistory.mockResolvedValue({
    items: [
      {
        report_task_id: 101,
        enqueue_id: 12,
        task_id: "sub-101",
        attempt: 1,
        attempt_index: 1,
        retry_kind: null,
        status: "failed",
        error_type: "API",
        error_reason: "首次失败",
        error_source: "subtask",
        started_at: "2026-12-15 10:00:00",
        finished_at: "2026-12-15 10:00:10",
        report_url: null,
      },
      {
        report_task_id: 102,
        enqueue_id: 12,
        task_id: "sub-102",
        attempt: 2,
        attempt_index: 2,
        retry_kind: "auto",
        status: "failed",
        error_type: "Prompt",
        error_reason: "自动重试失败",
        error_source: "subtask",
        started_at: "2026-12-15 10:01:00",
        finished_at: "2026-12-15 10:01:10",
        report_url: null,
      },
      {
        report_task_id: 103,
        enqueue_id: 12,
        task_id: "sub-103",
        attempt: 3,
        attempt_index: 3,
        retry_kind: "manual",
        status: "failed",
        error_type: "Prompt",
        error_reason: "手动重试失败",
        error_source: "subtask",
        started_at: "2026-12-15 10:02:00",
        finished_at: "2026-12-15 10:02:10",
        report_url: null,
      },
      {
        report_task_id: 104,
        enqueue_id: 13,
        task_id: "sub-104",
        attempt: 1,
        attempt_index: 4,
        retry_kind: "rerun",
        status: "success",
        error_type: null,
        error_reason: null,
        error_source: null,
        started_at: "2026-12-15 10:03:00",
        finished_at: "2026-12-15 10:03:10",
        report_url: "https://reports.example.com/104",
      },
    ],
  });
  renderDetails();
  await screen.findByText("sub-104");
  fireEvent.click(
    screen.getByRole("button", { name: "查看历史（重试 2 次）" }),
  );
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
  const historyTitle = await screen.findByText("历史请求记录 · C001");
  const dialog = historyTitle.closest(".ant-modal") as HTMLElement;
  const rows = within(dialog).getAllByRole("row").slice(1);
  expect(rows).toHaveLength(4);
  expect(rows[0]).toHaveTextContent("4");
  expect(rows[0]).toHaveTextContent("重跑");
  expect(rows[0]).toHaveTextContent("当前尝试");
  expect(rows[0]).toHaveTextContent("sub-104");
  expect(rows[1]).toHaveTextContent("手动重试");
  expect(rows[2]).toHaveTextContent("自动重试");
  expect(rows[3]).toHaveTextContent("首次");
  expect(rows[3]).toHaveTextContent("首次失败");
  expect(within(dialog).getByText("2026-12-15 10:00:10")).toBeInTheDocument();
  expect(
    within(dialog).getByRole("link", { name: "打开报告" }),
  ).toHaveAttribute("href", "https://reports.example.com/104");
}, 30000);

it("展示加载态、空态与失败态并可重试恢复", async () => {
  let resolveFirst: (value: unknown) => void = () => {};
  const first = new Promise((resolve) => {
    resolveFirst = resolve;
  });
  api.reportPoolJobReports
    .mockReturnValueOnce(first)
    .mockRejectedValueOnce(new Error("network down"))
    .mockResolvedValueOnce(reportsResponse([report()]));
  renderDetails();
  expect(await screen.findByText("正在加载报告")).toBeInTheDocument();
  resolveFirst(
    reportsResponse([], {
      total: 0,
      failure_summary: { total: 0, types: [] },
    }),
  );
  expect(await screen.findByText("暂无报告")).toBeInTheDocument();
  expect(screen.queryByText(/失败类型：/)).toBeNull();

  fireEvent.mouseDown(screen.getByRole("combobox", { name: "按状态筛选报告" }));
  fireEvent.click(await screen.findByText("已失败", { exact: true }));
  expect(
    await screen.findByText("报告列表加载失败，请重试"),
  ).toBeInTheDocument();
  expect(screen.getByText("报告加载失败")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "重试查询" }));
  expect(await screen.findByText("sub-101")).toBeInTheDocument();
  expect(screen.getByText("失败类型：Prompt 1")).toBeInTheDocument();
}, 30000);
