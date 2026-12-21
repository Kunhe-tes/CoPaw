import ReportPoolStatsTable from "./ReportPoolStatsTable";

/** 按主任务统计：接口恢复前仅展示兜底文案，不请求接口。 */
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
  void source;
  void start;
  void end;
  void refresh;
  return (
    <ReportPoolStatsTable
      title="按任务统计"
      groupTitle="主任务ID"
      items={[]}
      emptyText="主任务统计待接口接入"
      loading={false}
      refreshLabel="刷新主任务统计"
      onRefresh={() => undefined}
    />
  );
}
