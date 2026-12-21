import { useCallback } from "react";
import { managedBatchBoard } from "@/api/modules/managedBatchBoard";
import ReportPoolPauseButton from "./ReportPoolPauseButton";
import ReportPoolReportList, {
  type ReportPoolListQuery,
} from "./ReportPoolReportList";

/** 技能维度个人报告详情（scope = 渠道 + 技能 + 所选时间范围）。 */
export default function ReportPoolSkillTasks({
  source,
  skillId,
  skillName,
  start,
  end,
  onClose,
  onSkipped,
}: {
  source: string;
  skillId: string;
  skillName: string;
  start: string;
  end: string;
  onClose: () => void;
  onSkipped: () => void;
}) {
  const loadReports = useCallback(
    (query: ReportPoolListQuery, signal: AbortSignal) =>
      managedBatchBoard.reportPoolSkillReports(
        source,
        {
          skillId,
          startTime: start,
          endTime: end,
          ...query,
        },
        signal,
      ),
    [source, skillId, start, end],
  );
  const retryFailed = useCallback(
    () =>
      managedBatchBoard.retryFailedReportPoolBatch(source, {
        sourceId: source,
        scope: "skill",
        skillId,
        startTime: start,
        endTime: end,
      }),
    [source, skillId, start, end],
  );
  const rerunCompleted = useCallback(
    () =>
      managedBatchBoard.rerunReportPoolBatch(source, {
        sourceId: source,
        scope: "skill",
        skillId,
        startTime: start,
        endTime: end,
      }),
    [source, skillId, start, end],
  );
  const cancelUnfinished = useCallback(
    () =>
      managedBatchBoard.cancelUnfinishedReportPool(source, {
        sourceId: source,
        scope: "skill",
        skillId,
        startTime: start,
        endTime: end,
      }),
    [source, skillId, start, end],
  );
  return (
    <ReportPoolReportList
      title={`${skillName} · 报告任务`}
      source={source}
      dimension="skill"
      scopeDescription="当前渠道、所选技能与时间范围"
      showSapId
      showSkill={false}
      loadReports={loadReports}
      onClose={onClose}
      headerActions={
        <ReportPoolPauseButton
          source={source}
          skillId={skillId}
          scopeLabel={skillName}
          onChanged={onSkipped}
        />
      }
      onChanged={onSkipped}
      onRetryFailedBatch={retryFailed}
      onRerunCompletedBatch={rerunCompleted}
      onCancelUnfinishedBatch={cancelUnfinished}
    />
  );
}
