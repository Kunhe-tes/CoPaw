import { useCallback, useState } from "react";
import { managedBatchBoard } from "@/api/modules/managedBatchBoard";
import { useBoardResource } from "./useBoardResource";
import ReportPoolStatsTable from "./ReportPoolStatsTable";
import ReportPoolJobDetails from "./ReportPoolJobDetails";

/** 按主任务统计：仅依赖渠道与所选时间范围，刷新不影响其他三张表。 */
export default function ReportPoolJobStatsPanel({
  source,
  start,
  end,
  refresh,
}: {
  source: string;
  start: string;
  end: string;
  refresh: number;
}) {
  const [revision, setRevision] = useState(0);
  const [detailJob, setDetailJob] = useState<string | null>(null);
  const load = useCallback(
    (signal: AbortSignal) => {
      void refresh;
      void revision;
      return managedBatchBoard.reportPoolJobStats(
        source,
        { start_time: start, end_time: end },
        signal,
      );
    },
    [source, start, end, refresh, revision],
  );
  const resource = useBoardResource(load);
  const value = resource.value;
  const items = (value?.job_stats ?? []).map((item) => ({
    ...item,
    id: item.main_job_id,
    label: item.main_job_id,
  }));
  const reload = () => setRevision((current) => current + 1);
  return (
    <>
      <ReportPoolStatsTable
        title="按任务统计"
        groupTitle="主任务ID"
        items={items}
        loading={resource.loading}
        error={resource.error}
        refreshLabel="刷新主任务统计"
        onRefresh={reload}
        onOpen={({ id }) => setDetailJob(id)}
      />
      {detailJob && (
        <ReportPoolJobDetails
          key={JSON.stringify([detailJob, start, end])}
          source={source}
          mainJobId={detailJob}
          start={start}
          end={end}
          onClose={() => {
            setDetailJob(null);
            // 详情内可能执行过批量操作，关闭后刷新主任务统计以对齐计数。
            reload();
          }}
        />
      )}
    </>
  );
}
