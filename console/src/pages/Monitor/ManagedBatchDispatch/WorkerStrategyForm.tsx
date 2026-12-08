import { useState } from "react";
import { Alert, Button, Form, Input, InputNumber, Select } from "antd";
import { Trash2 } from "lucide-react";
import type {
  WorkerStrategyCreate,
  WorkerStrategyOperation,
  WorkerStrategyRecord,
} from "../../../api/modules/managedBatchBoard";
import styles from "./workers.module.less";

const maxInt = 2147483647;
const fields = [
  { name: "min_workers", label: "最小 Worker" },
  { name: "baseline_workers", label: "基线 Worker" },
  { name: "max_workers", label: "最大 Worker" },
  { name: "adjust_interval_seconds", label: "调整间隔（秒）" },
  { name: "feedback_window_seconds", label: "反馈窗口（秒）" },
  { name: "stale_execution_seconds", label: "执行过期阈值（秒）" },
] as const;
const operations: { value: WorkerStrategyOperation; label: string }[] = [
  { value: "hold", label: "保持" },
  { value: "add", label: "增加" },
  { value: "subtract", label: "减少" },
  { value: "multiply", label: "乘以" },
  { value: "divide", label: "除以" },
  { value: "set", label: "设为" },
];
const failureMessages: Record<string, string> = {
  worker_strategy_already_exists: "该策略 ID 已存在，请换一个 ID。",
  worker_strategy_reserved_id: "default 是系统保留的策略 ID，请换一个 ID。",
  worker_policy_global_admin_required: "需要任务管理权限才能管理策略。",
  cron_batch_manager_required: "需要任务管理权限才能管理策略。",
  worker_strategy_revision_conflict: "策略已被修改，请关闭表单并刷新策略列表。",
};

const aliases: Record<string, WorkerStrategyOperation> = {
  "+": "add",
  "-": "subtract",
  "*": "multiply",
  "/": "divide",
  sub: "subtract",
  mul: "multiply",
  div: "divide",
};

function strategyDraft(strategy?: WorkerStrategyRecord) {
  if (!strategy)
    return {
      description: "",
      min_workers: 1,
      baseline_workers: 1,
      max_workers: 1,
      adjust_interval_seconds: 300,
      feedback_window_seconds: 300,
      stale_execution_seconds: 7200,
      error_rate_rules: [],
    };
  return {
    strategy_id: strategy.strategy_id,
    ...Object.fromEntries(fields.map(({ name }) => [name, strategy[name]])),
    description: strategy.description ?? "",
    error_rate_rules: strategy.error_rate_rules.map((rule) => {
      const operation = rule.operation?.trim().toLowerCase() ?? "";
      return {
        min_error_rate: Number(rule.min_error_rate ?? 0) * 100,
        max_error_rate:
          rule.max_error_rate == null
            ? null
            : Number(rule.max_error_rate) * 100,
        operation:
          operations.find(({ value }) => value === operation)?.value ??
          aliases[operation] ??
          "hold",
        value: Number(rule.value ?? 0),
        reason: rule.reason ?? "",
      };
    }),
  };
}

function validateDraft(draft: WorkerStrategyCreate) {
  if (
    draft.min_workers > draft.baseline_workers ||
    draft.baseline_workers > draft.max_workers
  )
    return "Worker 数量须满足最小 ≤ 基线 ≤ 最大。";
  for (const [index, rule] of draft.error_rate_rules.entries()) {
    if (
      rule.max_error_rate != null &&
      rule.min_error_rate > rule.max_error_rate
    )
      return `第 ${index + 1} 条规则的失败率下限须小于或等于上限。`;
    if (
      ["add", "subtract", "set"].includes(rule.operation) &&
      !Number.isInteger(rule.value)
    )
      return `第 ${index + 1} 条规则的调整值须为整数。`;
    if (["multiply", "divide"].includes(rule.operation) && rule.value <= 0)
      return `第 ${index + 1} 条规则的倍数须大于 0。`;
  }
  return undefined;
}

export default function WorkerStrategyForm({
  saving,
  strategy,
  onSave,
}: {
  saving: boolean;
  strategy?: WorkerStrategyRecord;
  onSave: (values: WorkerStrategyCreate) => Promise<void>;
}) {
  const [form] = Form.useForm<WorkerStrategyCreate>();
  const [error, setError] = useState<string>();
  const submit = async (values: WorkerStrategyCreate) => {
    if (saving) return;
    const invalid = validateDraft(values);
    setError(invalid);
    if (invalid) return;
    try {
      await onSave({
        ...values,
        strategy_id: values.strategy_id.trim(),
        error_rate_rules: values.error_rate_rules.map((rule) => ({
          ...rule,
          min_error_rate: rule.min_error_rate / 100,
          max_error_rate:
            rule.max_error_rate == null ? null : rule.max_error_rate / 100,
        })),
      });
      form.resetFields();
    } catch (failure) {
      setError(
        (failure instanceof Error && failureMessages[failure.message]) ||
          "保存策略失败，请检查参数后重试。",
      );
    }
  };

  return (
    <Form<WorkerStrategyCreate>
      form={form}
      layout="vertical"
      disabled={saving}
      onFinish={(values) => void submit(values)}
      initialValues={strategyDraft(strategy)}
    >
      {error && (
        <Alert
          type="error"
          showIcon
          message={error}
          className={styles.policyNotice}
        />
      )}
      <div className={styles.strategyMetadata}>
        <Form.Item
          label="策略 ID"
          name="strategy_id"
          rules={[{ required: true, whitespace: true }]}
        >
          <Input maxLength={64} readOnly={Boolean(strategy)} />
        </Form.Item>
        <Form.Item label="策略说明" name="description">
          <Input maxLength={255} />
        </Form.Item>
      </div>
      <div className={styles.strategyFields}>
        {fields.map(({ name, label }) => (
          <Form.Item
            key={name}
            name={name}
            label={label}
            rules={[{ required: true }]}
          >
            <InputNumber
              min={1}
              max={maxInt}
              precision={0}
              className={styles.strategyNumber}
            />
          </Form.Item>
        ))}
      </div>
      <Form.List name="error_rate_rules">
        {(rules, { add, remove }) => (
          <>
            <h4 className={styles.policyTableTitle}>失败率调整规则</h4>
            <p className={styles.policyNotice}>
              区间含下限、不含上限。上限留空表示不限，上下限相同时仅匹配该值。
            </p>
            {rules.map(({ key, name }) => (
              <div key={key} className={styles.strategyRule}>
                <Form.Item
                  label="下限（%）"
                  name={[name, "min_error_rate"]}
                  rules={[{ required: true }]}
                >
                  <InputNumber
                    min={0}
                    max={100}
                    className={styles.strategyNumber}
                    aria-label={`规则 ${name + 1} 下限（%）`}
                  />
                </Form.Item>
                <Form.Item label="上限（%）" name={[name, "max_error_rate"]}>
                  <InputNumber
                    min={0}
                    max={100}
                    className={styles.strategyNumber}
                    aria-label={`规则 ${name + 1} 上限（%）`}
                  />
                </Form.Item>
                <Form.Item
                  label="调整方式"
                  name={[name, "operation"]}
                  rules={[{ required: true }]}
                >
                  <Select
                    options={operations}
                    aria-label={`规则 ${name + 1} 调整方式`}
                  />
                </Form.Item>
                <Form.Item
                  label="调整值"
                  name={[name, "value"]}
                  rules={[{ required: true }]}
                >
                  <InputNumber
                    min={0}
                    max={maxInt}
                    className={styles.strategyNumber}
                    aria-label={`规则 ${name + 1} 调整值`}
                  />
                </Form.Item>
                <Form.Item label="规则说明" name={[name, "reason"]}>
                  <Input maxLength={255} aria-label={`规则 ${name + 1} 说明`} />
                </Form.Item>
                <Button
                  type="text"
                  size="small"
                  aria-label={`删除规则 ${name + 1}`}
                  icon={<Trash2 size={14} />}
                  onClick={() => remove(name)}
                  className={styles.strategyRuleDelete}
                />
              </div>
            ))}
            <Button
              onClick={() =>
                add({
                  min_error_rate: 0,
                  max_error_rate: null,
                  value: 0,
                  operation: "hold",
                  reason: "",
                })
              }
            >
              添加规则
            </Button>
          </>
        )}
      </Form.List>
      <div className={styles.policySave}>
        <Button type="primary" htmlType="submit" loading={saving}>
          {strategy ? "保存策略" : "创建策略"}
        </Button>
      </div>
    </Form>
  );
}
