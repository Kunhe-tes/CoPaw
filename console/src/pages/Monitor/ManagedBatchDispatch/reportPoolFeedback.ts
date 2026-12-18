import type {
  ReportPoolCancelResponse,
  ReportPoolFailureSummary,
  ReportPoolRetryResponse,
  ReportPoolSkipResponse,
} from "@/api/modules/managedBatchBoard";

export type ReportPoolActionKind = "retry" | "rerun" | "cancel" | "skip";

/** 报告池操作 skipped/reasons 原因码到中文提示的映射。 */
export const reportPoolReasonLabels: Record<string, string> = {
  dispatch_outcome_confirmation_required: "受理结果未知需核实",
  attempt_in_progress: "在途执行中",
  latest_not_failed: "最新状态非失败",
  latest_not_completed: "最新状态未完成",
  not_found: "报告不存在",
  not_queued: "非排队中",
  in_flight_not_cancellable: "派发中或执行中不可撤销",
  report_not_found: "报告不存在",
  report_attempt_changed: "报告已产生新尝试，请刷新核对",
  storage_error: "存储异常，结果待核对",
};

export function failureSummaryText(summary?: ReportPoolFailureSummary | null) {
  if (!summary || summary.total <= 0) return "";
  const types = summary.types ?? [];
  const parts = types
    .filter((item) => Number(item.count) > 0)
    .map(
      (item) =>
        `${item.label || item.type || "未记录类型"} ${Number(item.count)}`,
    );
  if (!parts.length) return `失败类型：未记录类型 ${summary.total}`;
  return `失败类型：${parts.join("、")}`;
}

export function formatReportPoolReasons(reasons?: Record<string, number>) {
  if (!reasons) return "";
  return Object.entries(reasons)
    .filter(([, count]) => Number(count) > 0)
    .map(
      ([reason, count]) =>
        `${reportPoolReasonLabels[reason] ?? reason} ${Number(count)}`,
    )
    .join("、");
}

function withReasons(base: string, reasons?: Record<string, number>) {
  const detail = formatReportPoolReasons(reasons);
  return detail ? `${base}（${detail}）` : base;
}

/**
 * 将报告池单条/批量操作响应转换为中文结果提示。
 * 取消响应的 `cancelled` 是实际取消的排队报告数，`skipped` 为未取消/跳过数，
 * 派发中和执行中的报告会以 `in_flight_not_cancellable` 计入并原样展示。
 */
export function reportPoolResultText(
  action: ReportPoolActionKind,
  result:
    | ReportPoolRetryResponse
    | ReportPoolCancelResponse
    | ReportPoolSkipResponse,
): string {
  if (action === "skip") {
    const skip = result as ReportPoolSkipResponse;
    return withReasons(`已跳过 ${skip.skipped ?? 0} 条`, skip.reasons);
  }
  if (action === "cancel") {
    const cancel = result as ReportPoolCancelResponse;
    return withReasons(
      `已取消 ${cancel.cancelled ?? 0} 条，跳过 ${cancel.skipped ?? 0} 条`,
      cancel.reasons,
    );
  }
  const retry = result as ReportPoolRetryResponse;
  const verb = action === "rerun" ? "重跑" : "重试";
  return withReasons(
    `${verb}已排队 ${retry.queued ?? 0} 条，跳过 ${retry.skipped ?? 0} 条`,
    retry.reasons,
  );
}
