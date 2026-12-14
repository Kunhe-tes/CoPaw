import { useCallback, useState } from "react";
import {
  Alert,
  Button,
  Empty,
  Popconfirm,
  Spin,
  Space,
  Table,
  Tag,
  message,
} from "antd";
import type { ColumnsType } from "antd/es/table";
import {
  managedBatchBoard,
  type ReportPoolReport,
} from "@/api/modules/managedBatchBoard";
import { useBoardResource } from "./useBoardResource";
import { timeText } from "./format";

type Props = {
  source: string;
  sapId: string;
  traceId: string;
  jobId: string;
  onQueued?: () => void;
};

const statusLabels: Record<ReportPoolReport["status"], string> = {
  queued: "排队中",
  dispatching: "派发中",
  running: "执行中",
  success: "已完成",
  failed: "失败",
};
const unknownHandoff = (item: ReportPoolReport) =>
  item.error_type === "report_dispatch_outcome_unknown";

const columns = (
  onRetry: (item: ReportPoolReport) => void,
  retrying: boolean,
): ColumnsType<ReportPoolReport> => [
  {
    title: "客户",
    dataIndex: "cust_nm",
    render: (value, item) => value || item.custuid,
  },
  {
    title: "技能",
    ellipsis: true,
    render: (_, item) => item.skill_name || item.skill_id,
  },
  {
    title: "状态",
    dataIndex: "status",
    render: (value: ReportPoolReport["status"]) => (
      <Tag
        color={
          value === "success"
            ? "success"
            : value === "failed"
            ? "error"
            : "processing"
        }
      >
        {statusLabels[value]}
      </Tag>
    ),
  },
  { title: "尝试次数", dataIndex: "attempt" },
  { title: "重试次数", dataIndex: "retry_count" },
  { title: "开始时间", dataIndex: "started_at", render: timeText },
  {
    title: "操作",
    render: (_, item) => (
      <>
        {item.report_url && (
          <Button
            type="link"
            size="small"
            onClick={() => window.open(item.report_url!, "_blank", "noopener")}
          >
            打开报告
          </Button>
        )}
        {item.status === "failed" &&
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
          ))}
      </>
    ),
  },
];

export default function ReportPoolDetails({
  source,
  sapId,
  traceId,
  jobId,
  onQueued,
}: Props) {
  const [retrying, setRetrying] = useState(false);
  const [revision, setRevision] = useState(0);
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
  if (resource.loading) return <Spin aria-label="加载报告状态" />;
  if (resource.error)
    return <Alert type="error" showIcon message="报告状态加载失败，请重试" />;
  if (!resource.value?.items.length) return <Empty description="暂无报告" />;
  return (
    <>
      <Space style={{ marginBottom: 8 }}>
        <Button
          onClick={() => void retryAllFailed()}
          disabled={
            retrying ||
            !resource.value.items.some((item) => item.status === "failed")
          }
          loading={retrying}
        >
          重试所有失败报告
        </Button>
      </Space>
      <Table<ReportPoolReport>
        size="small"
        rowKey={(item) => `${item.custuid}:${item.skill_id}`}
        columns={columns((item) => void retry(item), retrying)}
        dataSource={resource.value.items}
        expandable={{
          rowExpandable: (item) => item.history.length > 1,
          expandedRowRender: (item) => (
            <Table
              size="small"
              rowKey="attempt"
              pagination={false}
              dataSource={item.history.slice(1)}
              columns={[
                { title: "往期尝试", dataIndex: "attempt" },
                {
                  title: "状态",
                  render: (_, entry) =>
                    statusLabels[entry.status as ReportPoolReport["status"]],
                },
                { title: "失败原因", dataIndex: "error_reason" },
                {
                  title: "报告",
                  render: (_, entry) =>
                    entry.report_url && (
                      <a
                        href={entry.report_url}
                        target="_blank"
                        rel="noopener noreferrer"
                      >
                        打开报告
                      </a>
                    ),
                },
              ]}
            />
          ),
        }}
        pagination={false}
      />
    </>
  );
}
