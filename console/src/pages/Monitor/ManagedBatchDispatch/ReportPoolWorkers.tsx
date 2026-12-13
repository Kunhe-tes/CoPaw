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
  type ReportPoolWorkerOccupant,
  type ReportPoolWorkersResponse,
} from "../../../api/modules/managedBatchBoard";
import type { CronDispatchCapacityItem } from "../../../api/modules/monitor";
import styles from "../CronBatchDispatch/index.module.less";
import workerStyles from "./workers.module.less";
import { timeText } from "./format";
import { useBoardResource } from "./useBoardResource";
import WorkerPolicyPanel from "./WorkerPolicyPanel";

const PAGE_SIZE = 20;
const statusLabels: Record<ReportPoolWorkerOccupant["status"], string> = {
  queued: "排队中",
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
    render: (_, row) =>
      row.status === "queued"
        ? timeText(row.enqueue_time)
        : row.started_at
        ? timeText(row.started_at)
        : "未开始",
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
  refresh,
  onPolicySaved,
}: {
  source: string;
  refresh: number;
  onPolicySaved?: () => void;
}) {
  const [page, setPage] = useState(1);
  const [capacityPage, setCapacityPage] = useState(1);
  const [skillId, setSkillId] = useState("");
  const [revision, setRevision] = useState(0);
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
  return (
    <>
      <section className={workerStyles.workerGrid}>
        <article className={`${styles.panel} ${workerStyles.leftColumn}`}>
          <div className={styles.panelHeader}>
            <div>
              <h2>当前报告池占用{value ? `（${value.total}）` : ""}</h2>
            </div>
            <Select
              aria-label="按技能筛选报告池"
              allowClear
              placeholder="全部技能"
              value={skillId || undefined}
              options={(value?.skills || []).map((skill) => ({
                label: skill,
                value: skill,
              }))}
              onChange={(next) => {
                setSkillId(next || "");
                setPage(1);
              }}
            />
            <Button onClick={() => setRevision((value) => value + 1)}>
              刷新占用
            </Button>
          </div>
          {resource.error ? (
            <Alert
              type="error"
              showIcon
              message="报告池占用查询失败，请刷新重试"
            />
          ) : resource.loading ? (
            <div className={workerStyles.policyLoading}>
              <Spin />
            </div>
          ) : (
            <>
              <Table<ReportPoolWorkerOccupant>
                size="small"
                rowKey="id"
                columns={occupantColumns}
                dataSource={value?.occupants || []}
                pagination={false}
                locale={{ emptyText: "暂无排队或执行中的报告" }}
              />
              <Pagination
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
