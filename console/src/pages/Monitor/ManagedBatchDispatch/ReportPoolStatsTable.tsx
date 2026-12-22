import type { ReactNode } from "react";
import { Alert, Button, Space, Table, Tag } from "antd";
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
  paused?: boolean;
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
  headerActions,
  refreshLabel,
  onRefresh,
}: {
  title: string;
  groupTitle: ReactNode;
  items: ReportPoolSummaryRow[];
  loading: boolean;
  error?: string;
  emptyText?: string;
  onOpen?: (item: ReportPoolSummaryRow) => void;
  headerActions?: ReactNode;
  refreshLabel: string;
  onRefresh: () => void;
}) {
  return (
    <article className={`${styles.panel} ${workerStyles.reportSkillSummary}`}>
      <div className={`${styles.panelHeader} ${workerStyles.statsHeader}`}>
        <h2>{title}</h2>
        <Space size={8} wrap>
          {headerActions}
          <Button
            size="small"
            onClick={onRefresh}
            loading={loading}
            disabled={loading}
          >
            {refreshLabel}
          </Button>
        </Space>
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
              width: headerActions ? "34%" : undefined,
              render: (_, item) => (
                <div className={workerStyles.summaryLabel}>
                  {onOpen ? (
                    <Button
                      type="link"
                      title={item.label}
                      aria-haspopup="dialog"
                      onClick={() => onOpen(item)}
                    >
                      {item.label}
                    </Button>
                  ) : (
                    <span>{item.label}</span>
                  )}
                  {item.paused && <Tag color="warning">已暂停</Tag>}
                </div>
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
