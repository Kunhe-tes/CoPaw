import { Tooltip } from "antd";
import type { ReportPoolFailureSummary as FailureSummary } from "@/api/modules/managedBatchBoard";
import { failureSummaryText } from "./reportPoolFeedback";
import styles from "./workers.module.less";

/**
 * 三个报告详情列表共用的失败子任务摘要。
 * 位于标题与列表内容之间：红色单行省略，悬停或键盘聚焦可查看完整文本。
 */
export default function ReportPoolFailureSummary({
  summary,
}: {
  summary?: FailureSummary | null;
}) {
  const text = failureSummaryText(summary);
  if (!text) return null;
  return (
    <div className={styles.reportFailureSummary}>
      <Tooltip title={text} trigger={["hover", "focus"]}>
        <span
          className={styles.reportFailureSummaryText}
          role="note"
          tabIndex={0}
          title={text}
          aria-label={text}
        >
          {text}
        </span>
      </Tooltip>
    </div>
  );
}
