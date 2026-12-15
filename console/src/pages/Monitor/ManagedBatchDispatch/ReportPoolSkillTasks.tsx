import { useCallback, useState } from "react";
import { Alert, Button, Modal, Popconfirm, Table, message } from "antd";
import {
  managedBatchBoard,
  type ReportPoolSkillTask,
} from "../../../api/modules/managedBatchBoard";
import { timeText } from "./format";
import { useBoardResource } from "./useBoardResource";
import { ReportPoolStatus } from "./reportPoolStatus";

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
  const [pageSize, setPageSize] = useState(20);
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
        pageSize,
      );
    },
    [source, skillId, page, pageSize, start, end, revision],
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
          <span>{skillName} · 报告任务</span>
          <Popconfirm
            title="跳过该技能下所有排队任务？"
            description="此操作覆盖当前渠道、所选时间范围内的所有分页。"
            onConfirm={skipQueued}
          >
            <Button
              danger
              loading={skipping}
              disabled={tasks.loading || !!tasks.error}
            >
              跳过全部排队任务
            </Button>
          </Popconfirm>
        </div>
      }
      width={980}
      onCancel={onClose}
      footer={null}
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
          pageSize,
          total: tasks.value?.total ?? 0,
          showSizeChanger: true,
          pageSizeOptions: [10, 20, 50, 100],
          onChange: (nextPage, nextSize) => {
            setPage(nextSize === pageSize ? nextPage : 1);
            setPageSize(nextSize);
          },
        }}
        columns={[
          { title: "客户UID", dataIndex: "custuid", ellipsis: true },
          { title: "客户经理UID", dataIndex: "sap_id", ellipsis: true },
          {
            title: "状态",
            dataIndex: "status",
            render: (status: ReportPoolSkillTask["status"]) => (
              <ReportPoolStatus status={status} />
            ),
          },
          {
            title: "重试次数",
            render: (_, item) => Math.max(0, item.attempt - 1),
          },
          { title: "开始时间", dataIndex: "started_at", render: timeText },
          { title: "结束时间", dataIndex: "finished_at", render: timeText },
        ]}
      />
    </Modal>
  );
}
