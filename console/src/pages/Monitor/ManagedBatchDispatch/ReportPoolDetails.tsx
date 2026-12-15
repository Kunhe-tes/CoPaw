import { useCallback, useState } from "react";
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
import type { ColumnsType } from "antd/es/table";
import {
  managedBatchBoard,
  type ReportPoolReport,
} from "@/api/modules/managedBatchBoard";
import { useBoardResource } from "./useBoardResource";
import { timeText } from "./format";
import { ReportPoolStatus, reportPoolStatusLabels } from "./reportPoolStatus";
import ReportPoolHistory from "./ReportPoolHistory";

type Props = {
  source: string;
  sapId: string;
  traceId: string;
  jobId: string;
  onClose: () => void;
  onQueued?: () => void;
};

const unknownHandoff = (item: ReportPoolReport) =>
  item.error_type === "report_dispatch_outcome_unknown";

const columns = (
  onRetry: (item: ReportPoolReport) => void,
  retrying: boolean,
  onHistory: (item: ReportPoolReport) => void,
): ColumnsType<ReportPoolReport> => [
  { title: "客户UID", dataIndex: "custuid", ellipsis: true },
  {
    title: "技能",
    ellipsis: true,
    render: (_, item) => item.skill_name || item.skill_id,
  },
  {
    title: "状态",
    dataIndex: "status",
    render: (_, item) => (
      <ReportPoolStatus
        status={item.status}
        errorType={item.error_type}
        errorReason={item.error_reason}
      />
    ),
  },
  {
    title: "重试次数",
    render: (_, item) =>
      item.retry_count > 0 ? (
        <Button type="link" size="small" onClick={() => onHistory(item)}>
          {item.retry_count}
        </Button>
      ) : (
        item.retry_count
      ),
  },
  {
    title: "开始时间",
    dataIndex: "started_at",
    render: timeText,
    sorter: (a, b) =>
      timeText(a.started_at).localeCompare(timeText(b.started_at)),
  },
  {
    title: "结束时间",
    dataIndex: "finished_at",
    render: timeText,
    sorter: (a, b) =>
      timeText(a.finished_at).localeCompare(timeText(b.finished_at)),
  },
  {
    title: "操作",
    render: (_, item) =>
      item.status === "failed" &&
      (unknownHandoff(item) ? (
        <Popconfirm
          title="确认原报告任务已停止或未受理？"
          description="外部服务可能已受理上一次请求。核实后再重试。"
          onConfirm={() => onRetry(item)}
        >
          <Button type="link" size="small" disabled={retrying}>
            核实后重试
          </Button>
        </Popconfirm>
      ) : (
        <Button
          type="link"
          size="small"
          disabled={retrying}
          onClick={() => onRetry(item)}
        >
          重试
        </Button>
      )),
  },
];

export default function ReportPoolDetails({
  source,
  sapId,
  traceId,
  jobId,
  onClose,
  onQueued,
}: Props) {
  const [retrying, setRetrying] = useState(false);
  const [revision, setRevision] = useState(0);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);
  const [customer, setCustomer] = useState("");
  const [status, setStatus] = useState<ReportPoolReport["status"]>();
  const [history, setHistory] = useState<ReportPoolReport>();
  const retry = useCallback(
    async (item: ReportPoolReport) => {
      setRetrying(true);
      try {
        const result = await managedBatchBoard.retryReportPool(source, {
          sourceId: source,
          sapId,
          traceId,
          jobId,
          custUid: item.custuid,
          skillId: item.skill_id,
          confirmedReportTaskId: unknownHandoff(item)
            ? item.report_task_id
            : undefined,
        });
        message.info(`已排队 ${result.queued} 条，跳过 ${result.skipped} 条`);
        setRevision((value) => value + 1);
        onQueued?.();
      } catch {
        message.error("报告重试提交失败，请重试");
      } finally {
        setRetrying(false);
      }
    },
    [source, sapId, traceId, jobId, onQueued],
  );
  const load = useCallback(
    (signal: AbortSignal) => {
      void revision;
      return managedBatchBoard.reportPoolReports(
        source,
        { sapId, traceId, jobId },
        signal,
      );
    },
    [source, sapId, traceId, jobId, revision],
  );
  const resource = useBoardResource(load);
  const retryAllFailed = useCallback(async () => {
    const failed = (resource.value?.items || []).filter(
      (item) => item.status === "failed",
    );
    if (!failed.length) return;
    setRetrying(true);
    let queued = 0;
    let skipped = 0;
    let needsConfirmation = 0;
    try {
      for (const item of failed) {
        const result = await managedBatchBoard.retryReportPool(source, {
          sourceId: source,
          sapId,
          traceId,
          jobId,
          custUid: item.custuid,
          skillId: item.skill_id,
        });
        queued += result.queued;
        skipped += result.skipped;
        needsConfirmation +=
          result.reasons.dispatch_outcome_confirmation_required || 0;
      }
      message.info(
        `已排队 ${queued} 条，跳过 ${skipped} 条${
          needsConfirmation ? `，其中 ${needsConfirmation} 条需单独核实` : ""
        }`,
      );
      setRevision((value) => value + 1);
      onQueued?.();
    } catch {
      message.error("部分报告重试提交失败，请刷新核对后重试");
    } finally {
      setRetrying(false);
    }
  }, [resource.value, source, sapId, traceId, jobId, onQueued]);
  const items = resource.value?.items ?? [];
  const canRetry = !retrying && items.some((item) => item.status === "failed");
  const visibleItems = items.filter(
    (item) =>
      (!status ||
        item.status === status ||
        (status === "running" && item.status === "dispatching")) &&
      item.custuid.toLowerCase().includes(customer.trim().toLowerCase()),
  );
  return (
    <Modal
      open
      title={
        <div
          style={{
            display: "flex",
            justifyContent: "space-between",
            flexWrap: "wrap",
            gap: 8,
            marginRight: 32,
          }}
        >
          <span>个人报告 · {sapId}</span>
          <Popconfirm
            title="重试所有失败报告？"
            description="应用于当前客户经理、本次执行下所有失败报告，覆盖全部分页。"
            disabled={!canRetry}
            onConfirm={retryAllFailed}
          >
            <Button disabled={!canRetry} loading={retrying}>
              重试所有失败报告
            </Button>
          </Popconfirm>
        </div>
      }
      footer={null}
      width={980}
      onCancel={onClose}
    >
      {resource.error && (
        <Alert type="error" showIcon message="报告状态加载失败，请重试" />
      )}
      <Space wrap style={{ marginBottom: 8 }}>
        <Select
          aria-label="按状态筛选报告"
          placeholder="全部状态"
          style={{ width: 140 }}
          allowClear
          value={status}
          options={(
            Object.keys(reportPoolStatusLabels) as ReportPoolReport["status"][]
          )
            .filter((value) => value !== "dispatching")
            .map((value) => ({ value, label: reportPoolStatusLabels[value] }))}
          onChange={(value) => {
            setStatus(value);
            setPage(1);
          }}
        />
        <Input
          aria-label="按客户UID筛选报告"
          placeholder="客户UID"
          allowClear
          value={customer}
          onChange={(event) => {
            setCustomer(event.target.value);
            setPage(1);
          }}
        />
      </Space>
      <Table<ReportPoolReport>
        size="small"
        loading={resource.loading}
        rowKey={(item) => `${item.custuid}:${item.skill_id}`}
        columns={columns((item) => void retry(item), retrying, setHistory)}
        dataSource={visibleItems}
        locale={{ emptyText: "暂无报告" }}
        pagination={{
          current: page,
          pageSize,
          showSizeChanger: true,
          pageSizeOptions: [10, 20, 50, 100],
        }}
        onChange={(pagination, _, __, extra) => {
          const nextSize = pagination.pageSize ?? 20;
          setPage(
            extra.action === "sort" || nextSize !== pageSize
              ? 1
              : pagination.current ?? 1,
          );
          setPageSize(nextSize);
        }}
      />
      {history && (
        <ReportPoolHistory
          customer={history.custuid}
          entries={history.history}
          onClose={() => setHistory(undefined)}
        />
      )}
    </Modal>
  );
}
