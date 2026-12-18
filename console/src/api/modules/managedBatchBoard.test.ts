import { beforeEach, describe, expect, it, vi } from "vitest";
import { managedBatchBoard, retryCandidates } from "./managedBatchBoard";

const mocked = vi.hoisted(() => vi.fn().mockResolvedValue({}));
vi.mock("../request", () => ({ request: mocked }));
describe("新版看板独立契约", () => {
  beforeEach(() => mocked.mockClear());
  it("跳过前查询本批可跳过数量，确认时提交预览数量", async () => {
    await managedBatchBoard.previewSkipRemaining("bank", "id/a");
    await managedBatchBoard.skipRemaining("bank", "id/a", 3);
    const path =
      "/scheduler/cron/managed-dispatch/batches/id%2Fa/skip-remaining";
    const headers = { "X-Source-Id": "bank" };
    expect(mocked.mock.calls).toEqual([
      [path, { headers }],
      [path, { headers, method: "POST", body: '{"expected_count":3}' }],
    ]);
  });
  it("失败悬停使用独立只读汇总，传递全局筛选而不带列表分页", async () => {
    await managedBatchBoard.failureSummary("bank", {
      start_time: "2026-11-05T00:00:00Z",
      status: "failed",
      query: "a%",
    });
    expect(mocked).toHaveBeenCalledWith(
      "/monitor/cron/managed-dispatch/failure-summary?start_time=2026-11-05T00%3A00%3A00Z&status=failed&query=a%25",
      expect.objectContaining({ headers: { "X-Source-Id": "bank" } }),
    );
    expect(mocked.mock.calls[0][1].method).toBeUndefined();
  });
  it("查询和写入只走新服务路径，来源放在 Header", async () => {
    await managedBatchBoard.batches("bank", { query: "a%", page: 2 });
    expect(mocked).toHaveBeenLastCalledWith(
      "/monitor/cron/managed-dispatch/batches?query=a%25&page=2",
      expect.objectContaining({ headers: { "X-Source-Id": "bank" } }),
    );
    await managedBatchBoard.failures("bank", "id/a", [
      "other",
      "execution_timeout",
    ]);
    expect(mocked.mock.calls[1][0]).toBe(
      "/scheduler/cron/managed-dispatch/batches/id%2Fa/failures?types=other&types=execution_timeout",
    );
    const body = {
      request_id: "stable",
      candidates: [],
      confirm_stopped: true,
    };
    await managedBatchBoard.retry("bank", "batch", body);
    expect(mocked).toHaveBeenLastCalledWith(
      "/scheduler/cron/managed-dispatch/batches/batch/retry",
      expect.objectContaining({ method: "POST", body: JSON.stringify(body) }),
    );
  });
  it("提交只投递六个候选版本字段，不回传用户、角色或正文", () => {
    const item = {
      member_id: "m",
      execution_id: "uuid",
      member_version: 1,
      execution_version: 2,
      definition_version: 3,
      business_attempt: 1,
      tenant_id: "alice",
      job_id: "job",
      failure_type: "other",
      status: "error",
      transport_only: false,
      execution_definition_version: 1,
    };
    expect(retryCandidates([item])).toEqual([
      {
        member_id: "m",
        execution_id: "uuid",
        member_version: 1,
        execution_version: 2,
        definition_version: 3,
        business_attempt: 1,
      },
    ]);
  });
  it("后续组带偏移量并拒绝未按偏移量返回的旧响应", async () => {
    const signal = new AbortController().signal;
    mocked.mockResolvedValueOnce({ offset: 200, items: [] });
    await managedBatchBoard.failures("bank", "batch", ["other"], signal, 200);
    expect(mocked).toHaveBeenCalledWith(
      "/scheduler/cron/managed-dispatch/batches/batch/failures?types=other&offset=200",
      expect.objectContaining({ signal }),
    );
    await expect(
      managedBatchBoard.failures("bank", "batch", ["other"], signal, 200),
    ).rejects.toThrow("接口未返回请求的失败成员范围");
  });
  it("查询个人报告状态并将手动重试提交到报告池队列", async () => {
    const signal = new AbortController().signal;
    await managedBatchBoard.reportPoolReports(
      "bank",
      { sapId: "SAP1", traceId: "TR1", jobId: "JOB1", custUid: "C1" },
      signal,
    );
    expect(mocked).toHaveBeenCalledWith(
      "/monitor/report-pool/reports?sapId=SAP1&traceId=TR1&jobId=JOB1&custUid=C1",
      expect.objectContaining({ headers: { "X-Source-Id": "bank" }, signal }),
    );
    await managedBatchBoard.retryReportPool("bank", {
      sourceId: "bank",
      sapId: "SAP1",
      traceId: "TR1",
      jobId: "JOB1",
      custUid: "C1",
      skillId: "SK1",
    });
    expect(mocked).toHaveBeenLastCalledWith(
      "/scheduler/cron/report-pool/retry",
      expect.objectContaining({ method: "POST" }),
    );
    await managedBatchBoard.reportPoolStatuses(
      "bank",
      [{ sapId: "SAP1", traceId: "TR1", jobId: "JOB1" }],
      signal,
    );
    expect(mocked).toHaveBeenLastCalledWith(
      "/monitor/report-pool/member-statuses",
      expect.objectContaining({
        method: "POST",
        headers: { "X-Source-Id": "bank" },
        signal,
      }),
    );
    await managedBatchBoard.reportPoolWorkers(
      "bank",
      { page: 1, page_size: 20, skillId: "SK1" },
      signal,
    );
    expect(mocked).toHaveBeenLastCalledWith(
      "/monitor/cron/managed-dispatch/report-pool/workers?page=1&page_size=20&skillId=SK1",
      expect.objectContaining({
        headers: { "X-Source-Id": "bank" },
        signal,
      }),
    );
  });
  it("报告列表服务端筛选、双向排序与分页参数原样传递", async () => {
    const signal = new AbortController().signal;
    await managedBatchBoard.reportPoolReports(
      "bank",
      {
        sapId: "SAP1",
        traceId: "TR1",
        jobId: "JOB1",
        custUid: "C1",
        skillId: "SK1",
        status: "in_progress",
        sortBy: "started_at",
        sortOrder: "asc",
        page: 2,
        pageSize: 50,
      },
      signal,
    );
    expect(mocked).toHaveBeenLastCalledWith(
      "/monitor/report-pool/reports?sapId=SAP1&traceId=TR1&jobId=JOB1&custUid=C1&skillId=SK1&status=in_progress&sortBy=started_at&sortOrder=asc&page=2&pageSize=50",
      expect.objectContaining({
        headers: { "X-Source-Id": "bank" },
        signal,
      }),
    );
    await managedBatchBoard.reportPoolSkillReports(
      "bank",
      {
        skillId: "SK1",
        startTime: "2026-12-15T00:00:00Z",
        endTime: "2026-12-15T23:59:59Z",
        custUid: "C1",
        status: "failed",
        sortBy: "finished_at",
        sortOrder: "desc",
        page: 1,
        pageSize: 20,
      },
      signal,
    );
    expect(mocked).toHaveBeenLastCalledWith(
      "/monitor/report-pool/skill-reports?skillId=SK1&startTime=2026-12-15T00%3A00%3A00Z&endTime=2026-12-15T23%3A59%3A59Z&custUid=C1&status=failed&sortBy=finished_at&sortOrder=desc&page=1&pageSize=20",
      expect.objectContaining({
        headers: { "X-Source-Id": "bank" },
        signal,
      }),
    );
    await managedBatchBoard.reportPoolJobReports(
      "bank",
      {
        mainJobId: "MAIN1",
        startTime: "2026-12-15T00:00:00Z",
        endTime: "2026-12-15T23:59:59Z",
        custUid: "C1",
        status: "queued",
        sortBy: "started_at",
        sortOrder: "desc",
        page: 3,
        pageSize: 10,
      },
      signal,
    );
    expect(mocked).toHaveBeenLastCalledWith(
      "/monitor/report-pool/job-reports?mainJobId=MAIN1&startTime=2026-12-15T00%3A00%3A00Z&endTime=2026-12-15T23%3A59%3A59Z&custUid=C1&status=queued&sortBy=started_at&sortOrder=desc&page=3&pageSize=10",
      expect.objectContaining({
        headers: { "X-Source-Id": "bank" },
        signal,
      }),
    );
  });
  it("历史查询按完整身份定位并可指定尝试序号", async () => {
    const signal = new AbortController().signal;
    await managedBatchBoard.reportPoolReportHistory(
      "bank",
      {
        sapId: "SAP1",
        traceId: "TR1",
        jobId: "JOB1",
        custUid: "C1",
        skillId: "SK1",
        attemptIndex: 2,
      },
      signal,
    );
    expect(mocked).toHaveBeenLastCalledWith(
      "/monitor/report-pool/reports/history?sapId=SAP1&traceId=TR1&jobId=JOB1&custUid=C1&skillId=SK1&attemptIndex=2",
      expect.objectContaining({
        headers: { "X-Source-Id": "bank" },
        signal,
      }),
    );
  });
  it("个人报告池四张表走独立池视图接口", async () => {
    const signal = new AbortController().signal;
    await managedBatchBoard.reportPoolSkillStats(
      "bank",
      {
        start_time: "2026-12-15T00:00:00Z",
        end_time: "2026-12-15T23:59:59Z",
      },
      signal,
    );
    expect(mocked).toHaveBeenLastCalledWith(
      "/monitor/cron/managed-dispatch/report-pool/skill-stats?start_time=2026-12-15T00%3A00%3A00Z&end_time=2026-12-15T23%3A59%3A59Z",
      expect.objectContaining({
        headers: { "X-Source-Id": "bank" },
        signal,
      }),
    );
    await managedBatchBoard.reportPoolJobStats(
      "bank",
      {
        start_time: "2026-12-15T00:00:00Z",
        end_time: "2026-12-15T23:59:59Z",
      },
      signal,
    );
    expect(mocked).toHaveBeenLastCalledWith(
      "/monitor/cron/managed-dispatch/report-pool/job-stats?start_time=2026-12-15T00%3A00%3A00Z&end_time=2026-12-15T23%3A59%3A59Z",
      expect.objectContaining({
        headers: { "X-Source-Id": "bank" },
        signal,
      }),
    );
    await managedBatchBoard.reportPoolOccupants(
      "bank",
      { skillId: "SK1", page: 2, page_size: 20 },
      signal,
    );
    expect(mocked).toHaveBeenLastCalledWith(
      "/monitor/cron/managed-dispatch/report-pool/occupants?skillId=SK1&page=2&page_size=20",
      expect.objectContaining({
        headers: { "X-Source-Id": "bank" },
        signal,
      }),
    );
    await managedBatchBoard.reportPoolCapacity(
      "bank",
      {
        start_time: "2026-12-15T00:00:00Z",
        end_time: "2026-12-15T23:59:59Z",
        page: 1,
        page_size: 8,
      },
      signal,
    );
    expect(mocked).toHaveBeenLastCalledWith(
      "/monitor/cron/managed-dispatch/report-pool/capacity?start_time=2026-12-15T00%3A00%3A00Z&end_time=2026-12-15T23%3A59%3A59Z&page=1&page_size=8",
      expect.objectContaining({
        headers: { "X-Source-Id": "bank" },
        signal,
      }),
    );
  });
  it("重跑、跳过、取消与批量重试失败均 POST 并携带来源 Header", async () => {
    const rerun = {
      sourceId: "bank",
      sapId: "SAP1",
      traceId: "TR1",
      jobId: "JOB1",
      custUid: "C1",
      skillId: "SK1",
    };
    await managedBatchBoard.rerunReportPool("bank", rerun);
    expect(mocked).toHaveBeenLastCalledWith(
      "/scheduler/cron/report-pool/rerun",
      expect.objectContaining({
        method: "POST",
        headers: { "X-Source-Id": "bank" },
        body: JSON.stringify(rerun),
      }),
    );
    const skillScope = {
      sourceId: "bank",
      scope: "skill" as const,
      skillId: "SK1",
      startTime: "2026-12-15T00:00:00Z",
      endTime: "2026-12-15T23:59:59Z",
    };
    await managedBatchBoard.rerunReportPoolBatch("bank", skillScope);
    expect(mocked).toHaveBeenLastCalledWith(
      "/scheduler/cron/report-pool/rerun-batch",
      expect.objectContaining({
        method: "POST",
        headers: { "X-Source-Id": "bank" },
        body: JSON.stringify(skillScope),
      }),
    );
    const skip = { sourceId: "bank", reportTaskId: 101 };
    await managedBatchBoard.skipReportPoolTask("bank", skip);
    expect(mocked).toHaveBeenLastCalledWith(
      "/scheduler/cron/report-pool/tasks/skip",
      expect.objectContaining({
        method: "POST",
        headers: { "X-Source-Id": "bank" },
        body: JSON.stringify(skip),
      }),
    );
    const jobScope = {
      sourceId: "bank",
      scope: "job" as const,
      mainJobId: "MAIN1",
      startTime: "2026-12-15T00:00:00Z",
      endTime: "2026-12-15T23:59:59Z",
    };
    await managedBatchBoard.cancelUnfinishedReportPool("bank", jobScope);
    expect(mocked).toHaveBeenLastCalledWith(
      "/scheduler/cron/report-pool/cancel-unfinished",
      expect.objectContaining({
        method: "POST",
        headers: { "X-Source-Id": "bank" },
        body: JSON.stringify(jobScope),
      }),
    );
    const memberScope = {
      sourceId: "bank",
      scope: "member" as const,
      sapId: "SAP1",
      traceId: "TR1",
      jobId: "JOB1",
    };
    await managedBatchBoard.retryFailedReportPoolBatch("bank", memberScope);
    expect(mocked).toHaveBeenLastCalledWith(
      "/scheduler/cron/report-pool/retry-failed-batch",
      expect.objectContaining({
        method: "POST",
        headers: { "X-Source-Id": "bank" },
        body: JSON.stringify(memberScope),
      }),
    );
  });
  it("保留既有技能任务、批量跳过与趋势历史方法兼容", async () => {
    const signal = new AbortController().signal;
    await managedBatchBoard.reportPoolSkillTasks(
      "bank",
      "SK1",
      2,
      { start_time: "S", end_time: "E" },
      signal,
      50,
    );
    expect(mocked).toHaveBeenLastCalledWith(
      "/monitor/cron/managed-dispatch/report-pool/skill-tasks?skillId=SK1&page=2&page_size=50&start_time=S&end_time=E",
      expect.objectContaining({
        headers: { "X-Source-Id": "bank" },
        signal,
      }),
    );
    await managedBatchBoard.skipReportPoolSkillTasks("bank", "SK1", {
      start_time: "S",
      end_time: "E",
    });
    expect(mocked).toHaveBeenLastCalledWith(
      "/scheduler/cron/report-pool/skill-tasks/skip?skillId=SK1&start_time=S&end_time=E",
      expect.objectContaining({
        method: "POST",
        headers: { "X-Source-Id": "bank" },
      }),
    );
    await managedBatchBoard.reportPoolWorkerHistory(
      "bank",
      { start_time: "S", end_time: "E" },
      signal,
    );
    expect(mocked).toHaveBeenLastCalledWith(
      "/monitor/cron/managed-dispatch/report-pool/workers/history?start_time=S&end_time=E",
      expect.objectContaining({
        headers: { "X-Source-Id": "bank" },
        signal,
      }),
    );
  });
});
