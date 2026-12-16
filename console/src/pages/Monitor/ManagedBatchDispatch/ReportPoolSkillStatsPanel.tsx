import { useCallback, useState } from "react";
import { managedBatchBoard } from "@/api/modules/managedBatchBoard";
import { useBoardResource } from "./useBoardResource";
import ReportPoolStatsTable from "./ReportPoolStatsTable";
import ReportPoolPauseButton from "./ReportPoolPauseButton";
import ReportPoolSkillTasks from "./ReportPoolSkillTasks";

/** 按技能统计：仅依赖渠道与所选时间范围，刷新不影响其他三张表。 */
export default function ReportPoolSkillStatsPanel({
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
  const [detailSkill, setDetailSkill] = useState<{
    id: string;
    name: string;
  } | null>(null);
  const load = useCallback(
    (signal: AbortSignal) => {
      void refresh;
      void revision;
      return managedBatchBoard.reportPoolSkillStats(
        source,
        { start_time: start, end_time: end },
        signal,
      );
    },
    [source, start, end, refresh, revision],
  );
  const resource = useBoardResource(load);
  const value = resource.value;
  const skillName = (id: string) => value?.skill_names?.[id] || id;
  const items = (value?.skill_stats ?? []).map((item) => ({
    ...item,
    id: item.skill_id,
    label: skillName(item.skill_id),
  }));
  const reload = () => setRevision((current) => current + 1);
  return (
    <>
      <ReportPoolStatsTable
        title="按技能统计"
        groupTitle="技能名称"
        items={items}
        loading={resource.loading}
        error={resource.error}
        headerActions={
          <ReportPoolPauseButton source={source} onChanged={reload} />
        }
        refreshLabel="刷新技能统计"
        onRefresh={reload}
        onOpen={({ id, label }) => setDetailSkill({ id, name: label })}
      />
      {detailSkill && (
        <ReportPoolSkillTasks
          key={JSON.stringify([detailSkill.id, start, end])}
          source={source}
          skillId={detailSkill.id}
          skillName={detailSkill.name}
          start={start}
          end={end}
          onClose={() => setDetailSkill(null)}
          onSkipped={reload}
        />
      )}
    </>
  );
}
