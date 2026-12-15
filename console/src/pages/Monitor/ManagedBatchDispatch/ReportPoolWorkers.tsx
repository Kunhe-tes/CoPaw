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
} from "antd";
import type { ColumnsType } from "antd/es/table";
import { ChevronRight } from "lucide-react";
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
import WorkerTrendDialog from "./WorkerTrendDialog";
import ReportPoolSkillTasks from "./ReportPoolSkillTasks";
import ReportPoolHistory from "./ReportPoolHistory";
import { ReportPoolStatus } from "./reportPoolStatus";

const PAGE_SIZE = 20;
const CAPACITY_PAGE_SIZE = 8;
const occupantColumns = (
  skillName: (id: string) => string,
  showHistory: (row: ReportPoolWorkerOccupant) => void,
): ColumnsType<ReportPoolWorkerOccupant> => [
  {
    title: "任务ID",
    dataIndex: "task_id",
    ellipsis: true,
    render: (id) => id || "—",
  },
  { title: "客户UID", dataIndex: "custuid", ellipsis: true },
  { title: "客户经理ID", dataIndex: "sap_id", ellipsis: true },
  {
    title: "技能名称",
    ellipsis: true,
    render: (_, row) => skillName(row.skill_id),
  },
  {
    title: "入队时间",
    dataIndex: "enqueue_time",
    render: timeText,
  },
  {
    title: "状态",
    dataIndex: "status",
    render: (status: ReportPoolWorkerOccupant["status"], row) => (
      <div>
        <ReportPoolStatus status={status} />
        {row.attempt > 1 && (
          <Button
            type="default"
            size="small"
            aria-haspopup="dialog"
            className={workerStyles.reportRetryTag}
            onClick={() => showHistory(row)}
          >
            重试{row.attempt - 1}
          </Button>
        )}
      </div>
    ),
  },
];

function CapacityPanel({
  value,
  events,
  page,
  total,
  onPageChange,
  onOpen,
}: {
  value: CronDispatchCapacityItem | null;
  events: CronDispatchCapacityItem[];
  page: number;
  total: number;
  onPageChange: (page: number) => void;
  onOpen: (value: CronDispatchCapacityItem) => void;
}) {
  if (!value && total === 0) {
    return <Empty description="暂无报告池容量记录" />;
  }
  return (
    <div className={workerStyles.workerPanelBody}>
      {value && (
        <div
          className={`${styles.capacityList} ${workerStyles.capacityViewport}`}
        >
          <button
            type="button"
            className={styles.capacityRow}
            aria-label="查看个人报告池运行趋势"
            aria-haspopup="dialog"
            onClick={() => onOpen(value)}
          >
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
            <ChevronRight
              size={15}
              className={styles.capacityChevron}
              aria-hidden="true"
            />
          </button>
        </div>
      )}
      <div className={workerStyles.workerHistory}>
        <div className={styles.subSectionTitle}>
          区间内调整记录（{total} 条）
        </div>
        <div className={workerStyles.workerHistoryViewport}>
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
                render: (_, row) =>
                  `${row.success_count} / ${row.failure_count}`,
              },
              {
                title: "决策原因",
                dataIndex: "decision_reason",
                ellipsis: true,
              },
            ]}
          />
        </div>
        {total > 0 && (
          <Pagination
            aria-label="报告池容量历史分页"
            className={workerStyles.workerHistoryPagination}
            current={page}
            pageSize={CAPACITY_PAGE_SIZE}
            total={total}
            showSizeChanger={false}
            onChange={onPageChange}
          />
        )}
      </div>
    </div>
  );
}

type SummaryRow = Omit<ReportPoolSkillStats, "skill_id"> & {
  id: string;
  label: string;
};

function ReportPoolSummary({
  title,
  groupTitle,
  items,
  loading,
  error,
  emptyText = "暂无报告任务记录",
  onOpen,
}: {
  title: string;
  groupTitle: string;
  items: SummaryRow[];
  loading?: boolean;
  error?: boolean;
  emptyText?: string;
  onOpen?: (item: SummaryRow) => void;
}) {
  return (
    <article className={`${styles.panel} ${workerStyles.reportSkillSummary}`}>
      <div className={styles.panelHeader}>
        <h2>{title}</h2>
      </div>
      {error ? (
        <Alert type="error" showIcon message="报告池统计加载失败" />
      ) : (
        <Table<SummaryRow>
          size="small"
          rowKey="id"
          loading={loading}
          pagination={false}
          scroll={{ x: 460, y: 224 }}
          dataSource={items}
          locale={{ emptyText }}
          columns={[
            {
              title: groupTitle,
              render: (_, item) =>
                onOpen ? (
                  <Button
                    type="link"
                    aria-haspopup="dialog"
                    onClick={() => onOpen(item)}
                  >
                    {item.label}
                  </Button>
                ) : (
                  item.label
                ),
            },
            { title: "排队中", dataIndex: "queued", align: "right" },
            { title: "运行中", dataIndex: "in_progress", align: "right" },
            {
              title: "已完成",
              align: "right",
              render: (_, item) => (
                <span
                  className={workerStyles.completedCounts}
                  title="成功数 / 失败数 / 总数"
                >
                  <span>{item.success}</span>/<span>{item.failed}</span>/
                  {Number(item.success) + Number(item.failed)}
                </span>
              ),
            },
            {
              title: "已跳过",
              dataIndex: "skipped",
              align: "right",
              render: (value) => value ?? 0,
            },
          ]}
        />
      )}
    </article>
  );
}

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
  const [page, setPage] = useState(1);
  const [retryOccupant, setRetryOccupant] =
    useState<ReportPoolWorkerOccupant>();
  const loadRetryHistory = useCallback(
    async (signal: AbortSignal) => {
      if (!retryOccupant) return undefined;
      const result = await managedBatchBoard.reportPoolReports(
        source,
        {
          sapId: retryOccupant.sap_id,
          traceId: retryOccupant.trace_id,
          jobId: retryOccupant.job_id,
          custUid: retryOccupant.custuid,
          skillId: retryOccupant.skill_id,
        },
        signal,
      );
      const report = result.items.find(
        (item) => item.report_task_id === retryOccupant.id,
      );
      if (!report) throw new Error("当前尝试已变化，请刷新占用后重试");
      return report.history;
    },
    [source, retryOccupant],
  );
  const retryHistory = useBoardResource(loadRetryHistory);
  const capacityScope = JSON.stringify([source, start, end]);
  const [capacitySelection, setCapacitySelection] = useState({
    scope: capacityScope,
    page: 1,
  });
  const capacityPage =
    capacitySelection.scope === capacityScope ? capacitySelection.page : 1;
  const [skillId, setSkillId] = useState("");
  const [detailSkill, setDetailSkill] = useState<{
    id: string;
    name: string;
  } | null>(null);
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
          capacity_page_size: CAPACITY_PAGE_SIZE,
          skillId: skillId || undefined,
          start_time: start,
          end_time: end,
        },
        signal,
      );
    },
    [source, page, capacityPage, skillId, start, end, refresh, revision],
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
      <div className={workerStyles.reportSkillScope}>
        当前渠道 · 按所选区间的入队时间统计 · 每份报告取最新尝试
      </div>
      <section className={workerStyles.reportSummaryGrid}>
        <ReportPoolSummary
          title="按技能统计"
          groupTitle="技能名称"
          items={(value?.skill_stats ?? []).map((item) => ({
            ...item,
            id: item.skill_id,
            label: skillName(item.skill_id),
          }))}
          loading={resource.loading}
          error={Boolean(resource.error)}
          onOpen={({ id, label }) => setDetailSkill({ id, name: label })}
        />
        <ReportPoolSummary
          title="按任务统计"
          groupTitle="主任务ID"
          items={[]}
          emptyText="主任务统计待接口接入"
        />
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
                  columns={occupantColumns(skillName, setRetryOccupant)}
                  dataSource={value?.occupants || []}
                  scroll={{ x: 630 }}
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
          </div>
          {resource.loading ? (
            <Spin />
          ) : resource.error ? (
            <Alert type="error" showIcon message="容量历史查询失败" />
          ) : (
            <CapacityPanel
              value={value?.current_capacity || null}
              events={value?.capacity_events || []}
              page={capacityPage}
              total={value?.capacity_events_total ?? 0}
              onPageChange={(page) =>
                setCapacitySelection({ scope: capacityScope, page })
              }
              onOpen={setTrendPool}
            />
          )}
        </article>
      </section>
      {retryOccupant && (
        <ReportPoolHistory
          customer={retryOccupant.custuid}
          entries={retryHistory.value}
          loading={retryHistory.loading}
          error={retryHistory.error}
          onClose={() => setRetryOccupant(undefined)}
        />
      )}
      {detailSkill && (
        <ReportPoolSkillTasks
          key={JSON.stringify([detailSkill.id, start, end])}
          source={source}
          skillId={detailSkill.id}
          skillName={detailSkill.name}
          start={start}
          end={end}
          onClose={() => setDetailSkill(null)}
          onSkipped={() => setRevision((value) => value + 1)}
        />
      )}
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
    </>
  );
}
