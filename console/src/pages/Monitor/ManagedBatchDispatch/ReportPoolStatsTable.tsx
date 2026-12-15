import { Alert, Button, Table } from "antd";
import styles from "../CronBatchDispatch/index.module.less";
import workerStyles from "./workers.module.less";

export type ReportPoolSummaryRow = {
  id: string;
  label: string;
  queued: number;
  in_progress: number;
  success: number;
  failed: number;
  skipped: number;
};

/** 按技能统计 / 按主任务统计共用的卡片表格，刷新按钮只影响所属统计。 */
export default function ReportPoolStatsTable({
  title,
  groupTitle,
  items,
  loading,
  error,
  emptyText = "暂无报告任务记录",
  onOpen,
  refreshLabel,
  onRefresh,
}: {
  title: string;
  groupTitle: string;
  items: ReportPoolSummaryRow[];
  loading: boolean;
  error?: string;
  emptyText?: string;
  onOpen?: (item: ReportPoolSummaryRow) => void;
  refreshLabel: string;
  onRefresh: () => void;
}) {
  return (
    <article className={`${styles.panel} ${workerStyles.reportSkillSummary}`}>
      <div className={styles.panelHeader}>
        <h2>{title}</h2>
        <Button
          size="small"
          onClick={onRefresh}
          loading={loading}
          disabled={loading}
        >
          {refreshLabel}
        </Button>
      </div>
      {error ? (
        <Alert
          type="error"
          showIcon
          message={`${title}加载失败`}
          action={
            <Button size="small" onClick={onRefresh}>
              重试查询
            </Button>
          }
        />
      ) : (
        <Table<ReportPoolSummaryRow>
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
