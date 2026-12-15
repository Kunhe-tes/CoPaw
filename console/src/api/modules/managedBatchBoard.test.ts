import { beforeEach, describe, expect, it, vi } from "vitest";
import { managedBatchBoard, retryCandidates } from "./managedBatchBoard";

const mocked = vi.hoisted(() => vi.fn().mockResolvedValue({}));
vi.mock("../request", () => ({ request: mocked }));
describe("新版看板独立契约", () => {
  beforeEach(() => mocked.mockClear());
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
});
