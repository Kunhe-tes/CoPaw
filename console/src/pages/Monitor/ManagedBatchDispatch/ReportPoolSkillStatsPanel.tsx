import { useCallback, useState } from "react";
import { Button, Input, Popconfirm, message } from "antd";
import { managedBatchBoard } from "@/api/modules/managedBatchBoard";
import { useBoardResource } from "./useBoardResource";
import ReportPoolStatsTable from "./ReportPoolStatsTable";
import ReportPoolPauseButton from "./ReportPoolPauseButton";
import ReportPoolSkillTasks from "./ReportPoolSkillTasks";
import { reportPoolResultText } from "./reportPoolFeedback";
import styles from "./workers.module.less";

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
  const [skillFilter, setSkillFilter] = useState("");
  const [retrying, setRetrying] = useState(false);
  const [clearing, setClearing] = useState(false);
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
  const nameQuery = skillFilter.trim().toLowerCase();
  const filteredItems = items
    .filter(({ label }) => label.toLowerCase().includes(nameQuery))
    .sort((left, right) => right.queued - left.queued);
  const canRetry =
    !retrying &&
    !resource.loading &&
    Boolean(start && end) &&
    items.some(({ failed }) => failed > 0);
  const canClear =
    !clearing &&
    !resource.loading &&
    Boolean(start && end) &&
    items.some(({ queued }) => queued > 0);
  const reload = () => setRevision((current) => current + 1);
  const retryFailed = async () => {
    if (!canRetry) return;
    setRetrying(true);
    try {
      const result = await managedBatchBoard.retryFailedReportPoolBatch(
        source,
        {
          sourceId: source,
          scope: "source",
          startTime: start,
          endTime: end,
        },
      );
      message.info(reportPoolResultText("retry", result));
      reload();
    } catch {
      message.error("重试失败任务请求未完成，请刷新统计后重试");
    } finally {
      setRetrying(false);
    }
  };
  const clearQueued = async () => {
    if (!canClear) return;
    setClearing(true);
    try {
      const result = await managedBatchBoard.cancelUnfinishedReportPool(
        source,
        {
          sourceId: source,
          scope: "source",
          startTime: start,
          endTime: end,
        },
      );
      message.info(reportPoolResultText("cancel", result));
      reload();
    } catch {
      message.error("清理排队任务请求未完成，请刷新统计后重试");
    } finally {
      setClearing(false);
    }
  };
  return (
    <>
      <ReportPoolStatsTable
        title="按技能统计"
        groupTitle={
          <div className={styles.skillFilterHeader}>
            <span>技能名称</span>
            <Input
              aria-label="筛选技能名称"
              placeholder="按名称筛选"
              size="small"
              allowClear
              value={skillFilter}
              onChange={(event) => setSkillFilter(event.target.value)}
            />
          </div>
        }
        items={filteredItems}
        emptyText={nameQuery ? "没有匹配的技能" : undefined}
        loading={resource.loading}
        error={resource.error}
        headerActions={
          <>
            <Popconfirm
              title="确认重试所有失败任务？"
              description="将重试当前渠道、所选时间范围内所有技能的失败任务。名称筛选仅用于查看。"
              okText="确认重试"
              cancelText="取消"
              disabled={!canRetry}
              onConfirm={retryFailed}
            >
              <Button size="small" loading={retrying} disabled={!canRetry}>
                重试所有失败任务
              </Button>
            </Popconfirm>
            <Popconfirm
              title="确认清理所有排队任务？"
              description="将清理当前渠道、所选时间范围内所有技能的排队任务，名称筛选仅用于查看；派发中、执行中的任务不会撤销。"
              okText="确认清理"
              cancelText="取消"
              okButtonProps={{ danger: true }}
              disabled={!canClear}
              onConfirm={clearQueued}
            >
              <Button
                size="small"
                danger
                loading={clearing}
                disabled={!canClear}
              >
                一键清理所有排队任务
              </Button>
            </Popconfirm>
            <ReportPoolPauseButton source={source} onChanged={reload} />
          </>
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
