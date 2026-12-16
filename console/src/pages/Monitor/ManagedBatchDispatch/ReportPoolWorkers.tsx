import workerStyles from "./workers.module.less";
import ReportPoolSkillStatsPanel from "./ReportPoolSkillStatsPanel";
import ReportPoolJobStatsPanel from "./ReportPoolJobStatsPanel";
import ReportPoolOccupantsPanel from "./ReportPoolOccupantsPanel";
import ReportPoolCapacityPanel from "./ReportPoolCapacityPanel";

/**
 * 个人报告池四张表拆分独立请求与刷新：
 * - 按技能统计 / 报告池变动：随渠道与时间范围加载；
 * - 按主任务统计：接口恢复前仅展示兜底文案，不请求接口；
 * - 当前报告池占用：随渠道、技能筛选与分页加载，不随时间范围变化；
 * 各表刷新按钮只重载自身，不触发其他表请求。父级 refresh 变化时统一重载。
 */
export default function ReportPoolWorkers({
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
  return (
    <section className={workerStyles.reportPoolGrid}>
      <ReportPoolSkillStatsPanel
        key={`skill-stats-${source}`}
        source={source}
        start={start}
        end={end}
        refresh={refresh}
      />
      <ReportPoolJobStatsPanel
        key={`job-stats-${source}`}
        source={source}
        start={start}
        end={end}
        refresh={refresh}
      />
      <ReportPoolOccupantsPanel
        key={`occupants-${source}`}
        source={source}
        refresh={refresh}
      />
      <ReportPoolCapacityPanel
        key={`capacity-${source}`}
        source={source}
        start={start}
        end={end}
        refresh={refresh}
      />
    </section>
  );
}
