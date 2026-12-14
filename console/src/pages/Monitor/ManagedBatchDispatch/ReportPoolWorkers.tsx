import { useCallback, useState } from "react";
import {
  Alert,
  Button,
  Empty,
  Pagination,
  Progress,
  Select,
  Spin,
  Table,
  Tag,
} from "antd";
import type { ColumnsType } from "antd/es/table";
import {
  managedBatchBoard,
  type ReportPoolSkillStats,
  type ReportPoolWorkerOccupant,
  type ReportPoolWorkersResponse,
} from "../../../api/modules/managedBatchBoard";
import type { CronDispatchCapacityItem } from "../../../api/modules/monitor";
import styles from "../CronBatchDispatch/index.module.less";
import { loadWorkerHistory } from "../CronBatchDispatch/workerHistory";
import workerStyles from "./workers.module.less";
import { timeText } from "./format";
import { useBoardResource } from "./useBoardResource";
import WorkerPolicyPanel from "./WorkerPolicyPanel";
import WorkerTrendDialog from "./WorkerTrendDialog";

const PAGE_SIZE = 20;
const statusLabels: Record<ReportPoolWorkerOccupant["status"], string> = {
  dispatching: "派发中",
  running: "执行中",
};

const occupantColumns: ColumnsType<ReportPoolWorkerOccupant> = [
  {
    title: "客户",
    render: (_, row) => row.cust_name || row.custuid,
  },
  { title: "报告任务", dataIndex: "job_id", ellipsis: true },
  {
    title: "时间",
    render: (_, row) => (row.started_at ? timeText(row.started_at) : "未开始"),
  },
  {
    title: "状态",
    dataIndex: "status",
    render: (status: ReportPoolWorkerOccupant["status"], row) => (
      <span>
        <Tag color={status === "running" ? "blue" : "processing"}>
          {statusLabels[status]}
        </Tag>
        <Tag>{row.attempt} 次尝试</Tag>
      </span>
    ),
  },
];

function CapacityPanel({
  value,
  events,
}: {
  value: CronDispatchCapacityItem | null;
  events: CronDispatchCapacityItem[];
}) {
  if (!value) return <Empty description="暂无报告池容量记录" />;
  return (
    <div className={workerStyles.workerPanelBody}>
      <div className={styles.capacityList}>
        <div className={styles.capacityRow}>
          <span className={styles.capacityMeta}>
            <strong>个人报告池</strong>
            <span>{value.decision_reason || "未记录原因"}</span>
          </span>
          <Progress
            percent={Math.min(
              100,
              Math.round(
                (value.effective_workers / Math.max(value.max_workers, 1)) *
                  100,
              ),
            )}
            showInfo={false}
            size="small"
          />
          <span className={styles.capacityValue}>
            <strong>
              {value.effective_workers} / {value.max_workers}
            </strong>
            <span>有效并发 / 上限</span>
          </span>
        </div>
      </div>
      <div className={workerStyles.workerHistory}>
        <div className={styles.subSectionTitle}>
          区间内调整记录（{events.length} 条）
        </div>
        <Table<CronDispatchCapacityItem>
          size="small"
          rowKey="id"
          pagination={false}
          dataSource={events}
          columns={[
            { title: "时间", dataIndex: "created_at", render: timeText },
            {
              title: "有效并发",
              render: (_, row) =>
                `${row.previous_workers} → ${row.effective_workers}`,
            },
            {
              title: "成功 / 失败",
              render: (_, row) => `${row.success_count} / ${row.failure_count}`,
            },
            { title: "决策原因", dataIndex: "decision_reason", ellipsis: true },
          ]}
        />
      </div>
    </div>
  );
}

export default function ReportPoolWorkers({
  source,
  start,
  end,
  refresh,
  onPolicySaved,
}: {
  source: string;
  start: string;
  end: string;
  refresh: number;
  onPolicySaved?: () => void;
}) {
  const [page, setPage] = useState(1);
  const [capacityPage, setCapacityPage] = useState(1);
  const [skillId, setSkillId] = useState("");
  const [revision, setRevision] = useState(0);
  const [trendPool, setTrendPool] = useState<CronDispatchCapacityItem | null>(
    null,
  );
  const loadTrend = useCallback(
    (signal: AbortSignal) => {
      void refresh;
      if (!trendPool) return Promise.resolve(null);
      const cutoff = Math.min(Date.parse(end), Date.now());
      if (!(Date.parse(start) < cutoff)) return Promise.resolve(null);
      return loadWorkerHistory(
        (cursor) =>
          managedBatchBoard.reportPoolWorkerHistory(
            source,
            {
              start_time: start,
              end_time: new Date(cutoff).toISOString(),
              capacity_cursor: cursor,
            },
            signal,
          ),
        () => !signal.aborted,
      );
    },
    [trendPool, source, start, end, refresh],
  );
  const trend = useBoardResource(loadTrend);
  const load = useCallback(
    (signal: AbortSignal) => {
      void refresh;
      void revision;
      return managedBatchBoard.reportPoolWorkers(
        source,
        {
          page,
          page_size: PAGE_SIZE,
          capacity_page: capacityPage,
          capacity_page_size: 20,
          skillId: skillId || undefined,
        },
        signal,
      );
    },
    [source, page, capacityPage, skillId, refresh, revision],
  );
  const resource = useBoardResource(load);
  const value = resource.value as ReportPoolWorkersResponse | undefined;
  const selectSkill = (id: string) => {
    setSkillId(id);
    setPage(1);
  };
  const skillName = (id: string) => value?.skill_names?.[id] || id;
  return (
    <>
      <section className={`${styles.panel} ${workerStyles.reportSkillSummary}`}>
        <div className={styles.panelHeader}>
          <h2>按技能统计</h2>
          <span className={workerStyles.reportSkillScope}>
            当前渠道 · 每份报告按最新尝试统计
          </span>
        </div>
        {resource.error ? (
          <Alert type="error" showIcon message="技能统计加载失败" />
        ) : (
          <Table<ReportPoolSkillStats>
            size="small"
            rowKey="skill_id"
            loading={resource.loading}
            pagination={false}
            scroll={{ x: 540, y: 224 }}
            dataSource={value?.skill_stats || []}
            locale={{ emptyText: "暂无报告任务记录" }}
            columns={[
              {
                title: "技能",
                render: (_, item) => (
                  <Button
                    type="link"
                    onClick={() => selectSkill(item.skill_id)}
                  >
                    {skillName(item.skill_id)}
                  </Button>
                ),
              },
              { title: "排队积压", dataIndex: "queued", align: "right" },
              {
                title: "派发 / 执行中",
                dataIndex: "in_progress",
                align: "right",
              },
              {
                title: "已结束",
                align: "right",
                render: (_, item) => Number(item.success) + Number(item.failed),
              },
              { title: "成功", dataIndex: "success", align: "right" },
              { title: "失败", dataIndex: "failed", align: "right" },
            ]}
          />
        )}
      </section>
      <section className={workerStyles.workerGrid}>
        <article className={`${styles.panel} ${workerStyles.reportOccupants}`}>
          <div
            className={`${styles.panelHeader} ${workerStyles.reportOccupantsHeader}`}
          >
            <h2>当前报告池占用{value ? `（${value.total}）` : ""}</h2>
            <div className={workerStyles.reportOccupantsActions}>
              <span id="report-pool-skill-label">技能</span>
              <Select
                aria-labelledby="report-pool-skill-label"
                showSearch
                optionFilterProp="label"
                value={skillId}
                disabled={resource.loading}
                options={[
                  { label: "全部技能", value: "" },
                  ...Array.from(
                    new Set([
                      ...(value?.skills || []),
                      ...(skillId ? [skillId] : []),
                    ]),
                  ).map((skill) => ({ label: skillName(skill), value: skill })),
                ]}
                onChange={selectSkill}
              />
              <Button
                disabled={resource.loading}
                onClick={() => {
                  setPage(1);
                  setRevision((value) => value + 1);
                }}
              >
                刷新占用
              </Button>
            </div>
          </div>
          {resource.error ? (
            <Alert
              type="error"
              showIcon
              message="报告池占用查询失败，请刷新重试"
            />
          ) : resource.loading ? (
            <div className={workerStyles.reportOccupantsLoading} role="status">
              <Spin size="small" />
              正在加载报告池占用
            </div>
          ) : (
            <>
              <div className={workerStyles.reportOccupantsTable}>
                <Table<ReportPoolWorkerOccupant>
                  size="small"
                  rowKey="id"
                  columns={occupantColumns}
                  dataSource={value?.occupants || []}
                  pagination={false}
                  locale={{
                    emptyText: (
                      <Empty
                        image={Empty.PRESENTED_IMAGE_SIMPLE}
                        description={
                          skillId
                            ? "该技能暂无派发或执行中的报告"
                            : "暂无派发或执行中的报告"
                        }
                      >
                        {skillId && (
                          <Button onClick={() => selectSkill("")}>
                            查看全部技能
                          </Button>
                        )}
                      </Empty>
                    ),
                  }}
                />
              </div>
              <Pagination
                hideOnSinglePage
                aria-label="个人报告池占用分页"
                current={page}
                pageSize={PAGE_SIZE}
                total={value?.total || 0}
                showSizeChanger={false}
                onChange={setPage}
              />
            </>
          )}
        </article>
        <article className={`${styles.panel} ${workerStyles.rightPanel}`}>
          <div className={styles.panelHeader}>
            <h2>报告池变动</h2>
            <Button
              size="small"
              aria-haspopup="dialog"
              disabled={!value?.current_capacity}
              onClick={() => setTrendPool(value?.current_capacity ?? null)}
            >
              运行趋势
            </Button>
          </div>
          {resource.loading ? (
            <Spin />
          ) : resource.error ? (
            <Alert type="error" showIcon message="容量历史查询失败" />
          ) : (
            <CapacityPanel
              value={value?.current_capacity || null}
              events={value?.capacity_events || []}
            />
          )}
          {!resource.loading &&
            !resource.error &&
            (value?.capacity_events_total || 0) > 0 && (
              <Pagination
                aria-label="报告池容量历史分页"
                current={capacityPage}
                pageSize={20}
                total={value?.capacity_events_total || 0}
                showSizeChanger={false}
                onChange={setCapacityPage}
              />
            )}
        </article>
      </section>
      {trendPool && (
        <WorkerTrendDialog
          pool={trendPool}
          title="个人报告池"
          scope={{ source, start, end, refresh }}
          history={trend.value?.capacity_events ?? []}
          loading={trend.loading}
          error={trend.error}
          onClose={() => setTrendPool(null)}
        />
      )}
      {value?.policy && (
        <WorkerPolicyPanel
          policies={[value.policy]}
          loading={resource.loading}
          source={source}
          targetLabel="个人报告池"
          onSaved={onPolicySaved}
        />
      )}
    </>
  );
}
