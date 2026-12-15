import { useCallback, useEffect, useState } from "react";
import { Alert, Button, Empty, Pagination, Select, Spin, Table } from "antd";
import type { ColumnsType } from "antd/es/table";
import {
  managedBatchBoard,
  type ReportPoolWorkerOccupant,
} from "@/api/modules/managedBatchBoard";
import styles from "../CronBatchDispatch/index.module.less";
import workerStyles from "./workers.module.less";
import { timeText } from "./format";
import { useBoardResource } from "./useBoardResource";
import { ReportPoolStatus } from "./reportPoolStatus";
import ReportPoolHistory from "./ReportPoolHistory";

const PAGE_SIZE = 20;

function occupantAttemptNumber(row: ReportPoolWorkerOccupant) {
  return row.attempt_index ?? row.attempt;
}

function occupantHistoryLabel(row: ReportPoolWorkerOccupant) {
  if (
    row.retry_kind === "rerun" ||
    (row.attempt === 1 && occupantAttemptNumber(row) > 1)
  ) {
    return "重跑";
  }
  if (
    row.attempt > 1 &&
    (row.retry_kind === "auto" || row.retry_kind === "manual")
  ) {
    return row.retry_count ? `重试${row.retry_count}` : "重试";
  }
  return null;
}

function occupantColumns(
  skillName: (id: string) => string,
  showHistory: (row: ReportPoolWorkerOccupant) => void,
): ColumnsType<ReportPoolWorkerOccupant> {
  return [
    {
      title: "子任务ID",
      dataIndex: "task_id",
      ellipsis: true,
      render: (id: string | null | undefined) => id || "—",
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
      render: (status: ReportPoolWorkerOccupant["status"], row) => {
        const historyLabel = occupantHistoryLabel(row);
        return (
          <div>
            <ReportPoolStatus status={status} />
            {historyLabel && (
              <Button
                type="default"
                size="small"
                autoInsertSpace={false}
                aria-haspopup="dialog"
                className={workerStyles.reportRetryTag}
                onClick={() => showHistory(row)}
              >
                {historyLabel}
              </Button>
            )}
          </div>
        );
      },
    },
  ];
}

/**
 * 当前报告池占用：实时全量，仅依赖渠道、技能筛选与分页；
 * 时间范围变化不会重载本表，「刷新占用」也不触发其他表请求。
 */
export default function ReportPoolOccupantsPanel({
  source,
  refresh,
}: {
  source: string;
  refresh: number;
}) {
  const [page, setPage] = useState(1);
  const [skillId, setSkillId] = useState("");
  const [revision, setRevision] = useState(0);
  const [retryOccupant, setRetryOccupant] =
    useState<ReportPoolWorkerOccupant | null>(null);
  const load = useCallback(
    (signal: AbortSignal) => {
      void refresh;
      void revision;
      return managedBatchBoard.reportPoolOccupants(
        source,
        {
          skillId: skillId || undefined,
          page,
          page_size: PAGE_SIZE,
        },
        signal,
      );
    },
    [source, skillId, page, refresh, revision],
  );
  const resource = useBoardResource(load);
  const value = resource.value;
  const skillName = (id: string) => value?.skill_names?.[id] || id;
  const selectSkill = (id: string) => {
    setSkillId(id);
    setPage(1);
  };
  const reload = () => {
    setPage(1);
    setRevision((current) => current + 1);
  };

  useEffect(() => {
    if (!value) return;
    const lastPage = Math.max(1, Math.ceil(value.total / PAGE_SIZE));
    if (page > lastPage) setPage(lastPage);
  }, [page, value]);

  // 占用行重试详情直接查询历史接口，按占用身份/attempt 高亮，不校验是否仍为最新尝试。
  const loadRetryHistory = useCallback(
    (signal: AbortSignal) => {
      if (!retryOccupant) return Promise.resolve(undefined);
      return managedBatchBoard.reportPoolReportHistory(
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
    },
    [retryOccupant, source],
  );
  const retryHistory = useBoardResource(loadRetryHistory);

  return (
    <>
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
            <Button disabled={resource.loading} onClick={reload}>
              刷新占用
            </Button>
          </div>
        </div>
        {resource.error ? (
          <Alert
            type="error"
            showIcon
            message="报告池占用查询失败，请刷新重试"
            action={
              <Button size="small" onClick={reload}>
                重试
              </Button>
            }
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
                scroll={{ x: 700 }}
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
      {retryOccupant && (
        <ReportPoolHistory
          customer={retryOccupant.custuid}
          entries={retryHistory.value?.items}
          highlightReportTaskId={retryOccupant.id}
          highlightAttemptIndex={occupantAttemptNumber(retryOccupant)}
          loading={retryHistory.loading}
          error={retryHistory.error}
          onClose={() => setRetryOccupant(null)}
        />
      )}
    </>
  );
}
