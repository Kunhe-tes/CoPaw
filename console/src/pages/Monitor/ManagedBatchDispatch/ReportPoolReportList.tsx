import {
  useCallback,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import {
  Alert,
  Button,
  Input,
  Modal,
  Popconfirm,
  Select,
  Space,
  Table,
  message,
} from "antd";
import type { ColumnsType, TableProps } from "antd/es/table";
import type { SortOrder } from "antd/es/table/interface";
import {
  managedBatchBoard,
  type ReportPoolCancelResponse,
  type ReportPoolReport,
  type ReportPoolReportFilterStatus,
  type ReportPoolReportsResponse,
  type ReportPoolRetryResponse,
  type ReportPoolSkipResponse,
  type ReportPoolSortField,
  type ReportPoolSortOrder,
} from "@/api/modules/managedBatchBoard";
import { useBoardResource } from "./useBoardResource";
import { timeText } from "./format";
import { ReportPoolStatus } from "./reportPoolStatus";
import ReportPoolFailureSummary from "./ReportPoolFailureSummary";
import ReportPoolHistory from "./ReportPoolHistory";
import { reportPoolResultText } from "./reportPoolFeedback";
import styles from "./workers.module.less";

const DEFAULT_PAGE_SIZE = 20;
const PAGE_SIZE_OPTIONS = [10, 20, 50, 100];
const CUSTOMER_DEBOUNCE_MS = 250;

export type ReportPoolDimension = "member" | "skill" | "job";

export type ReportPoolListQuery = {
  custUid?: string;
  status?: ReportPoolReportFilterStatus;
  sortBy: ReportPoolSortField;
  sortOrder: ReportPoolSortOrder;
  page: number;
  pageSize: number;
};

type Props = {
  title: string;
  source: string;
  dimension: ReportPoolDimension;
  /** 批量操作二次确认中的范围描述，强调不受筛选与分页影响。 */
  scopeDescription: string;
  showSapId: boolean;
  showSkill: boolean;
  loadReports: (
    query: ReportPoolListQuery,
    signal: AbortSignal,
  ) => Promise<ReportPoolReportsResponse>;
  headerActions?: ReactNode;
  onClose: () => void;
  onChanged?: () => void;
  onRetryFailedBatch: () => Promise<ReportPoolRetryResponse>;
  onRerunCompletedBatch: () => Promise<ReportPoolRetryResponse>;
  onCancelUnfinishedBatch: () => Promise<ReportPoolCancelResponse>;
};

const statusFilterOptions: {
  value: ReportPoolReportFilterStatus;
  label: string;
}[] = [
  { value: "queued", label: "排队中" },
  { value: "in_progress", label: "进行中" },
  { value: "success", label: "已完成" },
  { value: "failed", label: "已失败" },
  { value: "skipped", label: "已跳过" },
];

/** 受理结果未知的失败报告需要二次核实后再重试。 */
const unknownHandoff = (item: ReportPoolReport) =>
  item.error_type === "report_dispatch_outcome_unknown";

const singleErrorText = {
  retry: "报告重试提交失败，请重试",
  rerun: "报告重跑提交失败，请重试",
  skip: "跳过排队报告失败，请重试",
};

const batchErrorText = {
  retry: "批量重试失败报告提交失败，请刷新核对后重试",
  rerun: "批量重跑已完成报告提交失败，请刷新核对后重试",
  cancel: "批量取消未完成报告失败，请刷新核对后重试",
};

/**
 * 个人报告三个维度（客户经理/技能/主任务）共用的详情列表：
 * 服务端筛选、排序、分页，统一列与操作、失败摘要行、历史弹窗与批量操作。
 */
export default function ReportPoolReportList({
  title,
  source,
  scopeDescription,
  showSapId,
  showSkill,
  loadReports,
  headerActions,
  onClose,
  onChanged,
  onRetryFailedBatch,
  onRerunCompletedBatch,
  onCancelUnfinishedBatch,
}: Props) {
  const [status, setStatus] = useState<ReportPoolReportFilterStatus>();
  const [customerDraft, setCustomerDraft] = useState("");
  const [customer, setCustomer] = useState("");
  const [sortBy, setSortBy] = useState<ReportPoolSortField>("finished_at");
  const [sortOrder, setSortOrder] = useState<ReportPoolSortOrder>("desc");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(DEFAULT_PAGE_SIZE);
  const [revision, setRevision] = useState(0);
  const [busy, setBusy] = useState<string | null>(null);
  const [historyTarget, setHistoryTarget] = useState<ReportPoolReport | null>(
    null,
  );

  // 客户 UID 输入去抖后再走服务端筛选；清空/修改都回到第一页。
  useEffect(() => {
    const timer = window.setTimeout(() => {
      const next = customerDraft.trim();
      if (next === customer) return;
      setCustomer(next);
      setPage(1);
    }, CUSTOMER_DEBOUNCE_MS);
    return () => window.clearTimeout(timer);
  }, [customerDraft, customer]);

  const query = useMemo<ReportPoolListQuery>(
    () => ({
      custUid: customer || undefined,
      status,
      sortBy,
      sortOrder,
      page,
      pageSize,
    }),
    [customer, status, sortBy, sortOrder, page, pageSize],
  );
  const load = useCallback(
    (signal: AbortSignal) => {
      void revision;
      return loadReports(query, signal);
    },
    [loadReports, query, revision],
  );
  const resource = useBoardResource(load);

  const loadHistory = useCallback(
    (signal: AbortSignal) => {
      if (!historyTarget) return Promise.resolve(undefined);
      return managedBatchBoard.reportPoolReportHistory(
        source,
        {
          sapId: historyTarget.sap_id,
          traceId: historyTarget.trace_id,
          jobId: historyTarget.job_id,
          custUid: historyTarget.custuid,
          skillId: historyTarget.skill_id,
        },
        signal,
      );
    },
    [historyTarget, source],
  );
  const historyResource = useBoardResource(loadHistory);

  const refreshAfterMutation = useCallback(() => {
    setRevision((value) => value + 1);
    onChanged?.();
  }, [onChanged]);

  const runSingle = async (
    kind: "retry" | "rerun" | "skip",
    item: ReportPoolReport,
  ) => {
    if (busy) return;
    setBusy(`${kind}-${item.report_task_id}`);
    try {
      let result: ReportPoolRetryResponse | ReportPoolSkipResponse;
      if (kind === "retry") {
        result = await managedBatchBoard.retryReportPool(source, {
          sourceId: source,
          sapId: item.sap_id,
          traceId: item.trace_id,
          jobId: item.job_id,
          custUid: item.custuid,
          skillId: item.skill_id,
          expectedReportTaskId: item.report_task_id,
          confirmedReportTaskId: unknownHandoff(item)
            ? item.report_task_id
            : undefined,
        });
      } else if (kind === "rerun") {
        result = await managedBatchBoard.rerunReportPool(source, {
          sourceId: source,
          sapId: item.sap_id,
          traceId: item.trace_id,
          jobId: item.job_id,
          custUid: item.custuid,
          skillId: item.skill_id,
          expectedReportTaskId: item.report_task_id,
        });
      } else {
        result = await managedBatchBoard.skipReportPoolTask(source, {
          sourceId: source,
          reportTaskId: item.report_task_id,
        });
      }
      message.info(reportPoolResultText(kind, result));
      refreshAfterMutation();
    } catch {
      message.error(singleErrorText[kind]);
    } finally {
      setBusy(null);
    }
  };

  const runBatch = async (
    kind: "retry" | "rerun" | "cancel",
    action: () => Promise<ReportPoolRetryResponse | ReportPoolCancelResponse>,
  ) => {
    if (busy) return;
    setBusy(`batch-${kind}`);
    try {
      const result = await action();
      message.info(reportPoolResultText(kind, result));
      setPage(1);
      refreshAfterMutation();
    } catch {
      message.error(batchErrorText[kind]);
    } finally {
      setBusy(null);
    }
  };

  const sortOrderFor = (field: ReportPoolSortField): SortOrder =>
    sortBy === field ? (sortOrder === "asc" ? "ascend" : "descend") : null;

  const handleTableChange: TableProps<ReportPoolReport>["onChange"] = (
    pagination,
    _filters,
    sorter,
    extra,
  ) => {
    const nextSize = pagination.pageSize ?? DEFAULT_PAGE_SIZE;
    if (extra.action === "sort") {
      const active = Array.isArray(sorter) ? sorter[0] : sorter;
      const field = active?.field;
      if (field === "started_at" || field === "finished_at") {
        setSortBy(field);
        setSortOrder(active?.order === "ascend" ? "asc" : "desc");
      }
      setPage(1);
      return;
    }
    if (nextSize !== pageSize) {
      setPageSize(nextSize);
      setPage(1);
      return;
    }
    setPage(pagination.current ?? 1);
  };

  const columns: ColumnsType<ReportPoolReport> = [
    { title: "客户UID", dataIndex: "custuid", width: 110, ellipsis: true },
    ...(showSapId
      ? [
          {
            title: "客户经理UID",
            dataIndex: "sap_id",
            width: 124,
            ellipsis: true,
          } as const,
        ]
      : []),
    ...(showSkill
      ? [
          {
            title: "技能",
            key: "skill",
            width: 112,
            ellipsis: true,
            render: (_: unknown, item: ReportPoolReport) =>
              item.skill_name || item.skill_id,
          } as const,
        ]
      : []),
    {
      title: "子任务ID",
      dataIndex: "task_id",
      width: 142,
      ellipsis: true,
      render: (value: string | null) => value || "—",
    },
    {
      title: "入队优先级",
      dataIndex: "job_level",
      width: 96,
      align: "right",
      render: (value: number | null) =>
        typeof value === "number" ? value : "—",
    },
    {
      title: "重试 / 重跑",
      width: 152,
      render: (_, item) => (
        <span className={styles.retryCounts}>
          <span>重试 </span>
          <Button
            type="link"
            size="small"
            aria-label={`查看历史（重试 ${item.retry_count} 次）`}
            onClick={() => setHistoryTarget(item)}
          >
            {item.retry_count}
          </Button>
          <span aria-hidden="true"> / </span>
          <span>重跑 </span>
          <Button
            type="link"
            size="small"
            aria-label={`查看历史（重跑 ${item.rerun_count ?? 0} 次）`}
            onClick={() => setHistoryTarget(item)}
          >
            {item.rerun_count ?? 0}
          </Button>
        </span>
      ),
    },
    {
      title: "状态",
      dataIndex: "status",
      width: 100,
      render: (_, item) => (
        <ReportPoolStatus
          status={item.status}
          errorType={item.error_type}
          errorReason={item.error_reason}
        />
      ),
    },
    {
      title: "开始时间",
      dataIndex: "started_at",
      width: 158,
      render: timeText,
      sorter: true,
      sortDirections: ["ascend", "descend"],
      sortOrder: sortOrderFor("started_at"),
    },
    {
      title: "结束时间",
      dataIndex: "finished_at",
      width: 158,
      render: timeText,
      sorter: true,
      sortDirections: ["ascend", "descend"],
      sortOrder: sortOrderFor("finished_at"),
    },
    {
      title: "操作",
      width: 224,
      render: (_, item) => {
        const disabled = busy !== null;
        return (
          <Space size={4} wrap>
            {item.status === "success" && (
              <Button
                type="link"
                size="small"
                disabled={disabled || item.rerunnable === false}
                loading={busy === `rerun-${item.report_task_id}`}
                onClick={() => void runSingle("rerun", item)}
              >
                重跑
              </Button>
            )}
            {item.status === "failed" &&
              (unknownHandoff(item) ? (
                <Popconfirm
                  title="确认原报告任务已停止或未受理？"
                  description="外部服务可能已受理上一次请求。核实后再重试。"
                  okText="确认重试"
                  cancelText="取消"
                  disabled={disabled}
                  onConfirm={() => runSingle("retry", item)}
                >
                  <Button
                    type="link"
                    size="small"
                    disabled={disabled || item.retryable === false}
                    loading={busy === `retry-${item.report_task_id}`}
                  >
                    核实后重试
                  </Button>
                </Popconfirm>
              ) : (
                <Button
                  type="link"
                  size="small"
                  disabled={disabled || item.retryable === false}
                  loading={busy === `retry-${item.report_task_id}`}
                  onClick={() => void runSingle("retry", item)}
                >
                  重试
                </Button>
              ))}
            {item.status === "queued" && (
              <Button
                type="link"
                size="small"
                disabled={disabled || item.skippable === false}
                loading={busy === `skip-${item.report_task_id}`}
                onClick={() => void runSingle("skip", item)}
              >
                跳过
              </Button>
            )}
            {item.report_url && (
              <Button
                type="link"
                size="small"
                href={item.report_url}
                target="_blank"
                rel="noopener noreferrer"
              >
                打开报告
              </Button>
            )}
            <Button
              type="link"
              size="small"
              onClick={() => setHistoryTarget(item)}
            >
              历史
            </Button>
          </Space>
        );
      },
    },
  ];

  const summary = resource.value?.failure_summary;
  const emptyText = resource.loading
    ? "正在加载报告"
    : resource.error
    ? "报告加载失败"
    : "暂无报告";
  const batchDisabled = busy !== null;

  return (
    <>
      <Modal
        open
        title={
          <div className={styles.reportListTitle}>
            <span>{title}</span>
            <Space wrap size={8}>
              {headerActions}
              <Popconfirm
                title="重试所有失败报告？"
                description={`覆盖${scopeDescription}内的全部失败报告，不受列表筛选与分页影响。受理结果未知的报告会跳过，不会自动重放。`}
                okText="确认重试"
                cancelText="取消"
                disabled={batchDisabled}
                onConfirm={() => runBatch("retry", onRetryFailedBatch)}
              >
                <Button
                  loading={busy === "batch-retry"}
                  disabled={batchDisabled}
                >
                  重试所有失败报告
                </Button>
              </Popconfirm>
              <Popconfirm
                title="重跑所有已完成报告？"
                description={`覆盖${scopeDescription}内的全部已完成报告，不受列表筛选与分页影响。最新未完成的报告会跳过。`}
                okText="确认重跑"
                cancelText="取消"
                disabled={batchDisabled}
                onConfirm={() => runBatch("rerun", onRerunCompletedBatch)}
              >
                <Button
                  loading={busy === "batch-rerun"}
                  disabled={batchDisabled}
                >
                  重跑所有已完成报告
                </Button>
              </Popconfirm>
              <Popconfirm
                title="取消所有未完成报告？"
                description={`覆盖${scopeDescription}内的全部未完成报告，不受列表筛选与分页影响。仅排队中的报告会被取消；派发中/执行中的报告不撤销，并在结果中返回数量。`}
                okText="确认取消"
                cancelText="取消"
                okButtonProps={{ danger: true }}
                disabled={batchDisabled}
                onConfirm={() => runBatch("cancel", onCancelUnfinishedBatch)}
              >
                <Button
                  danger
                  loading={busy === "batch-cancel"}
                  disabled={batchDisabled}
                >
                  取消所有未完成报告
                </Button>
              </Popconfirm>
            </Space>
          </div>
        }
        footer={null}
        width={1180}
        onCancel={onClose}
      >
        <Space wrap className={styles.reportListFilters}>
          <Select
            aria-label="按状态筛选报告"
            placeholder="全部状态"
            style={{ width: 150 }}
            allowClear
            value={status}
            options={statusFilterOptions}
            onChange={(value) => {
              setStatus(value);
              setPage(1);
            }}
          />
          <Input
            aria-label="按客户UID筛选报告"
            placeholder="客户UID"
            allowClear
            value={customerDraft}
            onChange={(event) => setCustomerDraft(event.target.value)}
          />
        </Space>
        {resource.error && (
          <Alert
            type="error"
            showIcon
            message="报告列表加载失败，请重试"
            action={
              <Button
                size="small"
                onClick={() => setRevision((value) => value + 1)}
              >
                重试查询
              </Button>
            }
          />
        )}
        <ReportPoolFailureSummary summary={summary} />
        <Table<ReportPoolReport>
          className={styles.reportListTable}
          size="small"
          loading={resource.loading}
          rowKey="report_task_id"
          columns={columns}
          dataSource={resource.value?.items ?? []}
          locale={{ emptyText }}
          scroll={{ x: showSapId ? 1220 : 1100 }}
          pagination={{
            current: page,
            pageSize,
            total: resource.value?.total ?? 0,
            showSizeChanger: true,
            pageSizeOptions: PAGE_SIZE_OPTIONS,
            showTotal: (total) => `共 ${total} 条`,
          }}
          onChange={handleTableChange}
        />
      </Modal>
      {historyTarget && (
        <ReportPoolHistory
          customer={historyTarget.custuid}
          entries={historyResource.value?.items}
          currentAttemptIndex={historyTarget.attempt_index}
          loading={historyResource.loading}
          error={historyResource.error}
          onClose={() => setHistoryTarget(null)}
        />
      )}
    </>
  );
}
