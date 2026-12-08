import { Descriptions, Table, Tag } from "antd";
import type { WorkerStrategyDetails } from "../../../api/modules/managedBatchBoard";
import workerStyles from "./workers.module.less";

type Rule = WorkerStrategyDetails["error_rate_rules"][number];
const operationLabels: Record<string, string> = {
  add: "增加",
  "+": "增加",
  subtract: "减少",
  sub: "减少",
  "-": "减少",
  multiply: "乘以",
  mul: "乘以",
  "*": "乘以",
  divide: "除以",
  div: "除以",
  "/": "除以",
  set: "设为",
};

const beijingClock = new Intl.DateTimeFormat("zh-CN", {
  timeZone: "Asia/Shanghai",
  hour: "2-digit",
  minute: "2-digit",
  hourCycle: "h23",
});

function percent(value: number | string) {
  return `${(Number(value) * 100).toLocaleString("zh-CN", {
    maximumFractionDigits: 4,
  })}%`;
}

export default function StrategyDetails({
  strategy,
  checkedAt,
}: {
  strategy: WorkerStrategyDetails;
  checkedAt?: string;
}) {
  const rows = strategy.error_rate_rules.map((rule, index) => ({
    ...rule,
    index,
  }));
  return (
    <>
      <Descriptions
        size="small"
        bordered
        column={{ xs: 1, sm: 2 }}
        items={[
          {
            key: "active",
            label: checkedAt ? "当前生效" : "策略 ID",
            children: <Tag color="blue">{strategy.strategy_id}</Tag>,
          },
          ...(checkedAt
            ? [
                {
                  key: "time",
                  label: "核对时间",
                  children: `${beijingClock.format(
                    new Date(checkedAt),
                  )}（北京时间）`,
                },
              ]
            : []),
          {
            key: "workers",
            label: "最小 / 基线 / 最大",
            children: `${strategy.min_workers} / ${strategy.baseline_workers} / ${strategy.max_workers}`,
          },
          {
            key: "interval",
            label: "调整间隔",
            children: `${strategy.adjust_interval_seconds} 秒`,
          },
          {
            key: "feedback",
            label: "反馈窗口",
            children: `${strategy.feedback_window_seconds} 秒`,
          },
          {
            key: "stale",
            label: "执行过期阈值",
            children: `${strategy.stale_execution_seconds} 秒`,
          },
        ]}
      />
      <h4 className={workerStyles.policyTableTitle}>失败率调整规则</h4>
      <Table<Rule & { index: number }>
        size="small"
        rowKey="index"
        pagination={false}
        dataSource={rows}
        locale={{ emptyText: "无调整规则" }}
        columns={[
          {
            title: "失败率",
            key: "rate",
            render: (_, rule) => {
              const min = rule.min_error_rate ?? 0;
              const max = rule.max_error_rate;
              if (max == null) return `${percent(min)} 及以上`;
              if (Number(min) === Number(max)) return `等于 ${percent(min)}`;
              return `[${percent(min)}, ${percent(max)})`;
            },
          },
          {
            title: "Worker 调整",
            key: "operation",
            render: (_, rule) => {
              const label =
                operationLabels[rule.operation?.trim().toLowerCase() || ""];
              return label ? `${label} ${rule.value ?? 0}` : "保持";
            },
          },
          { title: "规则说明", dataIndex: "reason", key: "reason" },
        ]}
      />
    </>
  );
}
