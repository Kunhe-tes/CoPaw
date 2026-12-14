import { useCallback, useState } from "react";
import { Alert, Button, Modal, Popconfirm, Table, message } from "antd";
import {
  managedBatchBoard,
  type ReportPoolSkillTask,
} from "../../../api/modules/managedBatchBoard";
import { timeText } from "./format";
import { useBoardResource } from "./useBoardResource";

const statuses: Record<ReportPoolSkillTask["status"], string> = {
  queued: "排队中",
  dispatching: "派发中",
  running: "执行中",
  success: "已完成",
  failed: "失败",
  skipped: "已跳过",
};

export default function ReportPoolSkillTasks({
  source,
  skillId,
  skillName,
  start,
  end,
  onClose,
  onSkipped,
}: {
  source: string;
  skillId: string;
  skillName: string;
  start: string;
  end: string;
  onClose: () => void;
  onSkipped: () => void;
}) {
  const [page, setPage] = useState(1);
  const [revision, setRevision] = useState(0);
  const [skipping, setSkipping] = useState(false);
  const load = useCallback(
    (signal: AbortSignal) => {
      void revision;
      return managedBatchBoard.reportPoolSkillTasks(
        source,
        skillId,
        page,
        { start_time: start, end_time: end },
        signal,
      );
    },
    [source, skillId, page, start, end, revision],
  );
  const tasks = useBoardResource(load);
  const skipQueued = async () => {
    setSkipping(true);
    try {
      const { skipped } = await managedBatchBoard.skipReportPoolSkillTasks(
        source,
        skillId,
        { start_time: start, end_time: end },
      );
      message.success(`已跳过 ${skipped} 条排队任务`);
      setPage(1);
      setRevision((value) => value + 1);
      onSkipped();
    } catch {
      message.error("跳过排队任务失败，请重试");
    } finally {
      setSkipping(false);
    }
  };

  return (
    <Modal
      open
      title={`${skillName} · 报告任务`}
      width={980}
      onCancel={onClose}
      footer={
        <Popconfirm
          title="跳过该技能下所有排队任务？"
          description="此操作覆盖当前渠道、所选时间范围内的所有分页。"
          onConfirm={skipQueued}
        >
          <Button danger loading={skipping} disabled={tasks.loading}>
            跳过全部排队任务
          </Button>
        </Popconfirm>
      }
    >
      {tasks.error && (
        <Alert type="error" showIcon message="技能任务查询失败" />
      )}
      <Table<ReportPoolSkillTask>
        rowKey="id"
        size="small"
        loading={tasks.loading}
        dataSource={tasks.value?.items || []}
        scroll={{ x: 780 }}
        pagination={{
          current: page,
          pageSize: 20,
          total: tasks.value?.total || 0,
          showSizeChanger: false,
          onChange: setPage,
        }}
        columns={[
          {
            title: "客户",
            dataIndex: "cust_name",
            render: (value) => value || "—",
          },
          { title: "custUid", dataIndex: "custuid", ellipsis: true },
          { title: "客户经理", dataIndex: "sap_id", ellipsis: true },
          {
            title: "状态",
            dataIndex: "status",
            render: (value: ReportPoolSkillTask["status"]) => statuses[value],
          },
          { title: "尝试次数", dataIndex: "attempt" },
          { title: "入队时间", dataIndex: "enqueue_time", render: timeText },
          { title: "结束时间", dataIndex: "finished_at", render: timeText },
        ]}
      />
    </Modal>
  );
}
