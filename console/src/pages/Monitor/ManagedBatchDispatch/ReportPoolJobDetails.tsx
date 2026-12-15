import { useCallback } from "react";
import { managedBatchBoard } from "@/api/modules/managedBatchBoard";
import ReportPoolReportList, {
  type ReportPoolListQuery,
} from "./ReportPoolReportList";

/** 主任务维度个人报告详情（scope = 渠道 + 主任务 + 所选时间范围）。 */
export default function ReportPoolJobDetails({
  source,
  mainJobId,
  start,
  end,
  onClose,
}: {
  source: string;
  mainJobId: string;
  start: string;
  end: string;
  onClose: () => void;
}) {
  const loadReports = useCallback(
    (query: ReportPoolListQuery, signal: AbortSignal) =>
      managedBatchBoard.reportPoolJobReports(
        source,
        {
          mainJobId,
          startTime: start,
          endTime: end,
          ...query,
        },
        signal,
      ),
    [source, mainJobId, start, end],
  );
  const retryFailed = useCallback(
    () =>
      managedBatchBoard.retryFailedReportPoolBatch(source, {
        sourceId: source,
        scope: "job",
        mainJobId,
        startTime: start,
        endTime: end,
      }),
    [source, mainJobId, start, end],
  );
  const rerunCompleted = useCallback(
    () =>
      managedBatchBoard.rerunReportPoolBatch(source, {
        sourceId: source,
        scope: "job",
        mainJobId,
        startTime: start,
        endTime: end,
      }),
    [source, mainJobId, start, end],
  );
  const cancelUnfinished = useCallback(
    () =>
      managedBatchBoard.cancelUnfinishedReportPool(source, {
        sourceId: source,
        scope: "job",
        mainJobId,
        startTime: start,
        endTime: end,
      }),
    [source, mainJobId, start, end],
  );
  return (
    <ReportPoolReportList
      title={`主任务报告 · ${mainJobId}`}
      source={source}
      dimension="job"
      scopeDescription="当前渠道、所选主任务与时间范围"
      showSapId
      showSkill
      loadReports={loadReports}
      onClose={onClose}
      onRetryFailedBatch={retryFailed}
      onRerunCompletedBatch={rerunCompleted}
      onCancelUnfinishedBatch={cancelUnfinished}
    />
  );
}
