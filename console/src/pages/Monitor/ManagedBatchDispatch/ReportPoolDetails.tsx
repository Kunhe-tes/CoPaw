import { useCallback } from "react";
import { managedBatchBoard } from "@/api/modules/managedBatchBoard";
import ReportPoolReportList, {
  type ReportPoolListQuery,
} from "./ReportPoolReportList";

type Props = {
  source: string;
  sapId: string;
  traceId: string;
  jobId: string;
  onClose: () => void;
  onQueued?: () => void;
};

/** 客户经理维度个人报告详情（scope = 渠道 + 客户经理 + 执行 Trace + 任务）。 */
export default function ReportPoolDetails({
  source,
  sapId,
  traceId,
  jobId,
  onClose,
  onQueued,
}: Props) {
  const loadReports = useCallback(
    (query: ReportPoolListQuery, signal: AbortSignal) =>
      managedBatchBoard.reportPoolReports(
        source,
        { sapId, traceId, jobId, ...query },
        signal,
      ),
    [source, sapId, traceId, jobId],
  );
  const retryFailed = useCallback(
    () =>
      managedBatchBoard.retryFailedReportPoolBatch(source, {
        sourceId: source,
        scope: "member",
        sapId,
        traceId,
        jobId,
      }),
    [source, sapId, traceId, jobId],
  );
  const rerunCompleted = useCallback(
    () =>
      managedBatchBoard.rerunReportPoolBatch(source, {
        sourceId: source,
        scope: "member",
        sapId,
        traceId,
        jobId,
      }),
    [source, sapId, traceId, jobId],
  );
  const cancelUnfinished = useCallback(
    () =>
      managedBatchBoard.cancelUnfinishedReportPool(source, {
        sourceId: source,
        scope: "member",
        sapId,
        traceId,
        jobId,
      }),
    [source, sapId, traceId, jobId],
  );
  return (
    <ReportPoolReportList
      title={`个人报告 · ${sapId}`}
      source={source}
      dimension="member"
      scopeDescription="当前客户经理、本次执行"
      showSapId={false}
      showSkill
      loadReports={loadReports}
      onClose={onClose}
      onChanged={onQueued}
      onRetryFailedBatch={retryFailed}
      onRerunCompletedBatch={rerunCompleted}
      onCancelUnfinishedBatch={cancelUnfinished}
    />
  );
}
