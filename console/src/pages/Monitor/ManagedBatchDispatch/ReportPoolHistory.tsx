import { Alert, Modal, Table, Tooltip } from "antd";
import type { ReportPoolReport } from "@/api/modules/managedBatchBoard";
import { reportPoolStatusLabels } from "./reportPoolStatus";

export default function ReportPoolHistory({
  customer,
  entries,
  loading,
  error,
  onClose,
}: {
  customer: string;
  entries?: ReportPoolReport["history"];
  loading?: boolean;
  error?: string;
  onClose: () => void;
}) {
  return (
    <Modal
      open
      title={`历史请求记录 · ${customer}`}
      footer={null}
      onCancel={onClose}
    >
      {error ? (
        <Alert type="error" showIcon message={error} />
      ) : (
        <Table
          size="small"
          loading={loading}
          rowKey="key"
          pagination={false}
          dataSource={entries?.slice(1).map((entry, index) => ({
            ...entry,
            key: index,
          }))}
          columns={[
            { title: "往期尝试", dataIndex: "attempt" },
            {
              title: "状态",
              render: (_, entry) =>
                reportPoolStatusLabels[
                  entry.status as ReportPoolReport["status"]
                ] ?? entry.status,
            },
            {
              title: "错误类型",
              dataIndex: "error_type",
              ellipsis: true,
              render: (value: string | null) => (
                <Tooltip title={value}>{value || "-"}</Tooltip>
              ),
            },
            {
              title: "失败详情",
              dataIndex: "error_reason",
              ellipsis: true,
              render: (value: string | null) => (
                <Tooltip title={value}>{value || "-"}</Tooltip>
              ),
            },
          ]}
        />
      )}
    </Modal>
  );
}
