import { useCallback, useState, type ReactNode } from "react";
import {
  Alert,
  Button,
  Descriptions,
  Modal,
  Spin,
  Table,
  Tag,
  Tooltip,
} from "antd";
import {
  managedBatchBoard,
  type ManagedSubtaskTarget,
  type ManagedSubtask,
} from "@/api/modules/managedBatchBoard";
import { timeText } from "./format";
import { useBoardResource } from "./useBoardResource";
import styles from "./memberSubtasks.module.less";

const PAGE_SIZE = 20;
const statuses: Record<string, { label: string; color: string }> = {
  SUC: { label: "成功", color: "success" },
  FAIL: { label: "失败", color: "error" },
  PART_SUC: { label: "部分成功", color: "warning" },
  TIMEOUT: { label: "超时", color: "error" },
};

function SubtaskDetail({
  target,
  taskId,
}: {
  target: ManagedSubtaskTarget;
  taskId: string;
}) {
  const load = useCallback(
    (signal: AbortSignal) =>
      managedBatchBoard.attemptSubtaskDetail(target, taskId, signal),
    [target, taskId],
  );
  const resource = useBoardResource(load);
  if (resource.loading) return <Spin aria-label="加载子任务详情" />;
  if (resource.error || !resource.value)
    return <Alert type="error" showIcon message="子任务详情加载失败，请重试" />;
  const item = resource.value;
  return (
    <Descriptions
      title={`子任务详情 · ${item.task_id}`}
      bordered
      size="small"
      column={{ xs: 1, sm: 2, md: 2 }}
      items={[
        { key: "customer", label: "客户名字", children: item.cust_nm || "—" },
        { key: "customer_id", label: "客户 ID", children: item.custuid || "—" },
        { key: "branch", label: "分行号", children: item.bbk_org_id || "—" },
        {
          key: "trace",
          label: "智能工场 trace_id",
          children: item.factory_trace_id || "—",
        },
        {
          key: "skills",
          label: "子任务技能 ID",
          children: (item.skill_names || item.skill_ids).join("、") || "—",
        },
      ]}
    />
  );
}

function SubtaskList({ target }: { target: ManagedSubtaskTarget }) {
  const [page, setPage] = useState(1);
  const [detail, setDetail] = useState<{ taskId: string; version: number }>();
  const load = useCallback(
    (signal: AbortSignal) =>
      managedBatchBoard.attemptSubtasks(target, page, PAGE_SIZE, signal),
    [target, page],
  );
  const resource = useBoardResource(load);
  if (resource.error)
    return (
      <Alert type="error" showIcon message="子任务列表加载失败，请关闭后重试" />
    );
  return (
    <>
      <div className={styles.caption}>
        开始时间取子任务登记时间，结束时间取终态确认时间。
      </div>
      <Table<ManagedSubtask>
        size="small"
        loading={resource.loading}
        rowKey="task_id"
        dataSource={resource.value?.items ?? []}
        locale={{ emptyText: "暂无子任务记录" }}
        scroll={{ x: 850 }}
        columns={[
          {
            title: "task_id",
            dataIndex: "task_id",
            width: 148,
            ellipsis: true,
          },
          {
            title: "状态",
            dataIndex: "status",
            width: 90,
            render: (status: string | null) => {
              const known = status ? statuses[status] : undefined;
              return (
                <Tag color={known?.color}>
                  {known?.label ?? (status || "待确认")}
                </Tag>
              );
            },
          },
          {
            title: "开始时间",
            dataIndex: "started_at",
            width: 156,
            render: timeText,
          },
          {
            title: "结束时间",
            dataIndex: "finished_at",
            width: 156,
            render: timeText,
          },
          {
            title: "错误类型",
            dataIndex: "error_type",
            width: 112,
            ellipsis: true,
            render: (value: string | null) => value || "—",
          },
          {
            title: "错误原因",
            dataIndex: "error_reason",
            ellipsis: { showTitle: false },
            render: (value: string | null) => (
              <Tooltip title={value} trigger={["hover", "focus"]}>
                <span tabIndex={value ? 0 : undefined}>{value || "—"}</span>
              </Tooltip>
            ),
          },
          {
            title: "详情",
            width: 76,
            render: (_, row) => (
              <Button
                type="link"
                size="small"
                aria-label={`查看子任务 ${row.task_id} 详情`}
                aria-pressed={detail?.taskId === row.task_id}
                onClick={() =>
                  setDetail((previous) => ({
                    taskId: row.task_id,
                    version: (previous?.version ?? 0) + 1,
                  }))
                }
              >
                详情
              </Button>
            ),
          },
        ]}
        pagination={{
          current: page,
          pageSize: PAGE_SIZE,
          total: resource.value?.total ?? 0,
          hideOnSinglePage: true,
          showSizeChanger: false,
          onChange: (next) => {
            setDetail(undefined);
            setPage(next);
          },
        }}
      />
      {detail && (
        <section className={styles.details} aria-live="polite">
          <SubtaskDetail
            key={detail.version}
            target={target}
            taskId={detail.taskId}
          />
        </section>
      )}
    </>
  );
}

export default function MemberSubtasks({
  target,
  label,
  children,
}: {
  target: ManagedSubtaskTarget;
  label: string;
  children: ReactNode;
}) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button
        type="button"
        className={styles.trigger}
        aria-label={label}
        aria-haspopup="dialog"
        onClick={(event) => {
          event.stopPropagation();
          setOpen(true);
        }}
      >
        {children}
      </button>
      <Modal
        title="子任务列表"
        open={open}
        width={1080}
        footer={null}
        onCancel={() => setOpen(false)}
      >
        {open && <SubtaskList target={target} />}
      </Modal>
    </>
  );
}
