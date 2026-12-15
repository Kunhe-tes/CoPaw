import { Tag, Tooltip } from "antd";
import type { ReportPoolReport } from "@/api/modules/managedBatchBoard";

type Status = ReportPoolReport["status"];

export const reportPoolStatusLabels: Record<Status, string> = {
  queued: "排队中",
  dispatching: "进行中",
  running: "进行中",
  success: "已完成",
  failed: "已失败",
  skipped: "已跳过",
};

const statusColors: Partial<Record<Status, string>> = {
  queued: "blue",
  dispatching: "processing",
  running: "processing",
  success: "success",
  failed: "error",
};

export function ReportPoolStatus({
  status,
  errorType,
  errorReason,
}: {
  status: Status;
  errorType?: string | null;
  errorReason?: string | null;
}) {
  const tag = (
    <Tag color={statusColors[status]}>{reportPoolStatusLabels[status]}</Tag>
  );
  if (status !== "failed" || (!errorType && !errorReason)) return tag;
  return (
    <Tooltip
      title={
        <>
          {errorType && <div>错误类型：{errorType}</div>}
          {errorReason && <div>失败详情：{errorReason}</div>}
        </>
      }
    >
      {tag}
    </Tooltip>
  );
}
