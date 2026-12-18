import { Alert, Button, Modal, Table, Tag, Tooltip } from "antd";
import type { ReportPoolHistoryItem } from "@/api/modules/managedBatchBoard";
import { timeText } from "./format";
import { ReportPoolStatus } from "./reportPoolStatus";
import styles from "./workers.module.less";

function retryKindLabel(entry: ReportPoolHistoryItem) {
  const retryKind = entry.retry_kind;
  if (retryKind === "auto") return "自动重试";
  if (retryKind === "manual") return "手动重试";
  if (retryKind === "rerun") return "重跑";
  const index = entry.attempt_index ?? entry.attempt;
  return index > 1 ? "重试" : "首次";
}

function attemptNumber(entry: ReportPoolHistoryItem) {
  return entry.attempt_index ?? entry.attempt;
}

function textCell(value: string | null | undefined) {
  if (!value) return "—";
  return (
    <Tooltip title={value} trigger={["hover", "focus"]}>
      <span className={styles.historyText} tabIndex={0}>
        {value}
      </span>
    </Tooltip>
  );
}

/**
 * 报告谱系全部尝试（新 → 旧），用于详情列表与占用行重试详情。
 * 列表入口标记最新/当前尝试；占用行入口按占用身份或 attempt 高亮对应尝试，
 * 不再要求占用尝试仍为最新尝试。
 */
export default function ReportPoolHistory({
  customer,
  entries,
  currentAttemptIndex,
  highlightReportTaskId,
  highlightAttemptIndex,
  loading,
  error,
  onClose,
}: {
  customer: string;
  entries?: ReportPoolHistoryItem[];
  currentAttemptIndex?: number | null;
  highlightReportTaskId?: number | null;
  highlightAttemptIndex?: number | null;
  loading?: boolean;
  error?: string;
  onClose: () => void;
}) {
  const sorted = [...(entries ?? [])].sort(
    (a, b) => attemptNumber(b) - attemptNumber(a),
  );
  const latestIndex = sorted.length ? attemptNumber(sorted[0]) : null;
  const currentIndex = currentAttemptIndex ?? latestIndex;
  const isHighlighted = (entry: ReportPoolHistoryItem) =>
    (highlightReportTaskId != null &&
      entry.report_task_id === highlightReportTaskId) ||
    (highlightAttemptIndex != null &&
      attemptNumber(entry) === highlightAttemptIndex);

  return (
    <Modal
      open
      title={`历史请求记录 · ${customer}`}
      width={1080}
      footer={null}
      onCancel={onClose}
    >
      {error ? (
        <Alert type="error" showIcon message={error} />
      ) : (
        <Table<ReportPoolHistoryItem>
          size="small"
          loading={loading}
          rowKey={(entry) =>
            String(
              entry.report_task_id ??
                `${entry.enqueue_id}-${entry.attempt_index}`,
            )
          }
          pagination={false}
          scroll={{ x: 1000 }}
          dataSource={sorted}
          locale={{ emptyText: "暂无历史尝试" }}
          rowClassName={(entry) =>
            isHighlighted(entry) ? styles.historyRowHighlight : ""
          }
          columns={[
            {
              title: "尝试序号",
              width: 120,
              render: (_, entry) => {
                const index = attemptNumber(entry);
                const highlighted = isHighlighted(entry);
                return (
                  <div className={styles.historyAttempt}>
                    <strong>{index}</strong>
                    {currentIndex != null && index === currentIndex && (
                      <Tag color="blue">当前尝试</Tag>
                    )}
                    {highlighted && <Tag color="gold">占用尝试</Tag>}
                  </div>
                );
              },
            },
            {
              title: "类型",
              width: 100,
              render: (_, entry) => retryKindLabel(entry),
            },
            {
              title: "状态",
              width: 96,
              render: (_, entry) => <ReportPoolStatus status={entry.status} />,
            },
            {
              title: "子任务ID",
              width: 140,
              render: (_, entry) =>
                entry.task_id ? textCell(entry.task_id) : "—",
            },
            {
              title: "开始时间",
              width: 158,
              render: (_, entry) => timeText(entry.started_at),
            },
            {
              title: "结束时间",
              width: 158,
              render: (_, entry) => timeText(entry.finished_at),
            },
            {
              title: "失败类型",
              width: 120,
              render: (_, entry) => textCell(entry.error_type),
            },
            {
              title: "失败详情",
              width: 210,
              render: (_, entry) => textCell(entry.error_reason),
            },
            {
              title: "报告",
              width: 96,
              render: (_, entry) =>
                entry.report_url ? (
                  <Button
                    type="link"
                    size="small"
                    href={entry.report_url}
                    target="_blank"
                    rel="noopener noreferrer"
                  >
                    打开报告
                  </Button>
                ) : (
                  "—"
                ),
            },
          ]}
        />
      )}
    </Modal>
  );
}
