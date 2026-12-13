import {
  useCallback,
  useId,
  useRef,
  useState,
  type MouseEventHandler,
} from "react";
import {
  Alert,
  Button,
  Descriptions,
  Empty,
  Form,
  Input,
  Modal,
  Select,
  Space,
  Spin,
  Table,
  Tabs,
  Tag,
  message,
} from "antd";
import { ArrowDown, ArrowUp, Trash2 } from "lucide-react";
import {
  managedBatchBoard,
  type WorkerPolicySettings,
  type WorkerPolicyUpdate,
  type WorkerPolicyWindow,
} from "../../../api/modules/managedBatchBoard";
import type { CronDispatchPolicyItem } from "../../../api/modules/monitor";
import styles from "../CronBatchDispatch/index.module.less";
import workerStyles from "./workers.module.less";
import { useBoardResource } from "./useBoardResource";
import WorkerStrategyCatalog from "./WorkerStrategyCatalog";
import StrategyDetails from "./WorkerStrategyDetails";

type Draft = Omit<WorkerPolicyUpdate, "revision">;
type StrategyChoice = { value: string; label: string };
type StrategyFieldPath =
  | "default_strategy_id"
  | ["strategy_schedule", number, "strategy_id"];

function shiftClock(value: string, hours: number) {
  const [hour, minute] = value.split(":");
  return `${String((Number(hour) + hours + 24) % 24).padStart(
    2,
    "0",
  )}:${minute}`;
}

function shiftSchedule(windows: WorkerPolicyWindow[], hours: number) {
  return windows.map((window) => ({
    ...window,
    start_time: shiftClock(window.start_time, hours),
    end_time: shiftClock(window.end_time, hours),
  }));
}

function StrategyField({
  name,
  label,
  options,
  onPreview,
}: {
  name: "default_strategy_id" | [number, "strategy_id"];
  label: string;
  options: StrategyChoice[];
  onPreview: MouseEventHandler<HTMLButtonElement>;
}) {
  const id = useId();
  return (
    <Form.Item
      label={typeof name === "string" ? label : "策略"}
      htmlFor={id}
      required
    >
      <Space.Compact block>
        <Form.Item name={name} rules={[{ required: true }]} noStyle>
          <Select
            id={id}
            aria-label={label}
            options={options}
            className={workerStyles.policyStrategyChoice}
          />
        </Form.Item>
        <Button
          aria-label={`查看${label}详情`}
          onClick={onPreview}
          disabled={options.length === 0}
        >
          详情
        </Button>
      </Space.Compact>
    </Form.Item>
  );
}

function StrategyPreview({
  source,
  options,
  initialId,
  onClose,
  onSelect,
}: {
  source: string;
  options: StrategyChoice[];
  initialId?: string;
  onClose: () => void;
  onSelect: (strategyId: string) => void;
}) {
  const [selected, setSelected] = useState(
    options.find(({ value }) => value === initialId)?.value ?? options[0].value,
  );
  const load = useCallback(
    (signal: AbortSignal) =>
      managedBatchBoard.workerStrategy(source, selected, signal),
    [source, selected],
  );
  const resource = useBoardResource(load);
  return (
    <Modal
      open
      title="策略详情"
      width={620}
      okText="选用该策略"
      cancelText="返回"
      okButtonProps={{ disabled: !resource.value }}
      onOk={() => {
        if (resource.value) onSelect(selected);
      }}
      onCancel={onClose}
    >
      <div className={workerStyles.policyPreviewChoice}>
        <Select
          aria-label="预览策略"
          value={selected}
          options={options}
          onChange={setSelected}
          className={workerStyles.strategyNumber}
          getPopupContainer={(triggerNode) =>
            triggerNode.parentElement ?? triggerNode
          }
        />
      </div>
      {resource.loading && (
        <div className={workerStyles.policyLoading}>
          <Spin />
        </div>
      )}
      {resource.error && (
        <Alert
          type="error"
          showIcon
          message="策略详情加载失败，请重新选择策略。"
        />
      )}
      {resource.value && <StrategyDetails strategy={resource.value} />}
    </Modal>
  );
}

function ScheduleForm({
  source,
  settings,
  saving,
  error,
  onSave,
  onCancel,
}: {
  source: string;
  settings: WorkerPolicySettings;
  saving: boolean;
  error?: string;
  onSave: (draft: Draft) => void;
  onCancel: () => void;
}) {
  const [form] = Form.useForm<Draft>();
  const [previewField, setPreviewField] = useState<StrategyFieldPath>();
  const trigger = useRef<HTMLButtonElement | null>(null);
  const openPreview =
    (field: StrategyFieldPath): MouseEventHandler<HTMLButtonElement> =>
    (event) => {
      trigger.current = event.currentTarget;
      setPreviewField(field);
    };
  const closePreview = () => {
    setPreviewField(undefined);
    requestAnimationFrame(() => trigger.current?.focus());
  };
  const options = settings.strategies.map(({ strategy_id, description }) => ({
    value: strategy_id,
    label: description ? `${strategy_id} · ${description}` : strategy_id,
  }));
  return (
    <Form<Draft>
      form={form}
      layout="vertical"
      disabled={saving}
      initialValues={{
        default_strategy_id: settings.default_strategy_id,
        strategy_schedule: shiftSchedule(settings.strategy_schedule, 8),
      }}
      onFinish={onSave}
    >
      {error && (
        <Alert
          type="error"
          showIcon
          message={error}
          className={workerStyles.policyNotice}
        />
      )}
      <StrategyField
        name="default_strategy_id"
        label="默认策略"
        options={options}
        onPreview={openPreview("default_strategy_id")}
      />
      <p className={workerStyles.policyNotice}>
        时段每天按北京时间执行。结束早于开始时跨午夜。重叠时使用排在前面的时段，其余时间用默认策略。
      </p>
      <Form.List name="strategy_schedule">
        {(fields, { add, remove, move }) => (
          <>
            {fields.map(({ key, name }) => (
              <div className={workerStyles.policyScheduleRow} key={key}>
                <Form.Item
                  label="开始"
                  name={[name, "start_time"]}
                  rules={[{ required: true }]}
                >
                  <Input type="time" aria-label={`时段 ${name + 1} 开始`} />
                </Form.Item>
                <Form.Item
                  label="结束"
                  name={[name, "end_time"]}
                  rules={[{ required: true }]}
                >
                  <Input type="time" aria-label={`时段 ${name + 1} 结束`} />
                </Form.Item>
                <StrategyField
                  name={[name, "strategy_id"]}
                  label={`时段 ${name + 1} 策略`}
                  options={options}
                  onPreview={openPreview([
                    "strategy_schedule",
                    name,
                    "strategy_id",
                  ])}
                />
                <Space size={2} className={workerStyles.policyScheduleActions}>
                  <Button
                    type="text"
                    size="small"
                    aria-label={`上移时段 ${name + 1}`}
                    icon={<ArrowUp size={14} />}
                    disabled={saving || name === 0}
                    onClick={() => move(name, name - 1)}
                  />
                  <Button
                    type="text"
                    size="small"
                    aria-label={`下移时段 ${name + 1}`}
                    icon={<ArrowDown size={14} />}
                    disabled={saving || name === fields.length - 1}
                    onClick={() => move(name, name + 1)}
                  />
                  <Button
                    type="text"
                    size="small"
                    aria-label={`删除时段 ${name + 1}`}
                    icon={<Trash2 size={14} />}
                    onClick={() => remove(name)}
                  />
                </Space>
              </div>
            ))}
            <Button
              onClick={() => add({ strategy_id: settings.default_strategy_id })}
            >
              添加时段
            </Button>
          </>
        )}
      </Form.List>
      <div className={workerStyles.policySave}>
        <Space>
          <Button disabled={saving} onClick={onCancel}>
            取消编辑
          </Button>
          <Button type="primary" htmlType="submit" loading={saving}>
            保存配置
          </Button>
        </Space>
      </div>
      {previewField && options.length > 0 && (
        <StrategyPreview
          source={source}
          options={options}
          initialId={form.getFieldValue(previewField)}
          onClose={closePreview}
          onSelect={(id) => {
            form.setFieldValue(previewField, id);
            closePreview();
          }}
        />
      )}
    </Form>
  );
}

function saveErrorMessage(error: unknown) {
  if (!(error instanceof Error)) return "保存策略失败，请重试";
  if (error.message === "worker_policy_revision_conflict")
    return "配置已被修改。请取消编辑并刷新后再试。";
  if (error.message === "worker_policy_invalid_strategy")
    return "所选策略已停用或删除，请选择可用策略。";
  return "保存策略失败，请重试";
}

function ModelConfiguration({
  policies,
  source,
  loading,
  catalogRevision,
  targetLabel,
  onSaved,
}: {
  policies: CronDispatchPolicyItem[];
  source: string;
  loading: boolean;
  catalogRevision: number;
  targetLabel: string;
  onSaved?: () => void;
}) {
  const [selected, setSelected] = useState("");
  const [editing, setEditing] = useState<WorkerPolicySettings>();
  const [saving, setSaving] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const [error, setError] = useState<string>();
  const keyOf = (policy: CronDispatchPolicyItem) =>
    JSON.stringify([policy.provider_id, policy.model_id]);
  const policy =
    policies.find((item) => keyOf(item) === selected) ?? policies[0];
  const providerId = policy?.provider_id;
  const modelId = policy?.model_id;
  const reload = () => setRefresh((value) => value + 1);
  const load = useCallback(
    (signal: AbortSignal) => {
      void catalogRevision;
      void refresh;
      if (!providerId || !modelId) return Promise.resolve(null);
      return managedBatchBoard.workerPolicy(
        source,
        { provider_id: providerId, model_id: modelId },
        signal,
      );
    },
    [source, providerId, modelId, catalogRevision, refresh],
  );
  const resource = useBoardResource(load);
  const settings = resource.value;
  const save = async (draft: Draft) => {
    if (!editing || !policy || saving) return;
    if (
      draft.strategy_schedule.some((item) => item.start_time === item.end_time)
    ) {
      setError("同一时段的开始和结束时间须不同。");
      return;
    }
    setSaving(true);
    setError(undefined);
    try {
      await managedBatchBoard.saveWorkerPolicy(source, policy, {
        default_strategy_id: draft.default_strategy_id,
        strategy_schedule: shiftSchedule(draft.strategy_schedule, -8),
        revision: editing.revision,
      });
      setEditing(undefined);
      reload();
      onSaved?.();
      message.success("时段配置已保存");
    } catch (failure) {
      setError(saveErrorMessage(failure));
      if (
        failure instanceof Error &&
        failure.message === "worker_policy_revision_conflict"
      )
        reload();
    } finally {
      setSaving(false);
    }
  };

  return (
    <Spin spinning={(loading || resource.loading) && !editing}>
      {resource.error && (
        <Alert
          type="error"
          showIcon
          message={`${targetLabel}配置加载失败`}
          action={
            <Button size="small" onClick={reload}>
              重试
            </Button>
          }
        />
      )}
      {!policy && !loading && <Empty description={`暂无${targetLabel}配置`} />}
      {policy && (
        <div className={workerStyles.policyToolbar}>
          <Space wrap>
            <Select
              aria-label={`选择${targetLabel}`}
              className={workerStyles.policyPicker}
              value={keyOf(policy)}
              options={policies.map((item) => ({
                value: keyOf(item),
                label: item.provider_id + " / " + item.model_id,
              }))}
              onChange={setSelected}
              disabled={Boolean(editing)}
            />
            <Tag color={policy.enabled ? "green" : undefined}>
              {policy.enabled ? "启用" : "停用"}
            </Tag>
          </Space>
          {!editing && settings?.editable && (
            <Button
              type="primary"
              onClick={() => {
                setError(undefined);
                setEditing(settings);
              }}
            >
              编辑{targetLabel}配置
            </Button>
          )}
        </div>
      )}
      {editing && (
        <div className={styles.policyCard}>
          <ScheduleForm
            source={source}
            settings={{
              ...editing,
              strategies: settings?.strategies ?? editing.strategies,
            }}
            saving={saving}
            error={error}
            onSave={(draft) => void save(draft)}
            onCancel={() => {
              setEditing(undefined);
              setError(undefined);
            }}
          />
        </div>
      )}
      {settings && !editing && (
        <>
          <Descriptions
            size="small"
            column={1}
            items={[
              {
                key: "default",
                label: "默认策略",
                children: <strong>{settings.default_strategy_id}</strong>,
              },
            ]}
          />
          <h4 className={workerStyles.policyTableTitle}>
            每日时段（北京时间）
          </h4>
          <Table
            size="small"
            pagination={false}
            locale={{ emptyText: "全天使用默认策略" }}
            dataSource={shiftSchedule(settings.strategy_schedule, 8).map(
              (item, index) => ({ ...item, index }),
            )}
            rowKey="index"
            columns={[
              { title: "开始", dataIndex: "start_time" },
              { title: "结束", dataIndex: "end_time" },
              { title: "策略", dataIndex: "strategy_id" },
            ]}
          />
          <h4 className={workerStyles.policyTableTitle}>当前生效策略</h4>
          <StrategyDetails
            strategy={settings.active_strategy}
            checkedAt={settings.checked_at}
          />
        </>
      )}
    </Spin>
  );
}

export default function WorkerPolicyPanel({
  policies,
  loading,
  source,
  targetLabel = "模型",
  onSaved,
}: {
  policies: CronDispatchPolicyItem[];
  loading: boolean;
  source: string;
  targetLabel?: string;
  onSaved?: () => void;
}) {
  const [catalogRevision, setCatalogRevision] = useState(0);
  const [tab, setTab] = useState("models");
  return (
    <article className={`${styles.panel} ${workerStyles.policyPanel}`}>
      <div className={styles.panelHeader}>
        <h2>{targetLabel}策略</h2>
        {tab !== "strategies" && (
          <Button size="small" onClick={() => setTab("strategies")}>
            新增 / 修改策略
          </Button>
        )}
      </div>
      <Tabs
        activeKey={tab}
        onChange={setTab}
        items={[
          {
            key: "models",
            label: `${targetLabel}配置`,
            children: (
              <ModelConfiguration
                policies={policies}
                loading={loading}
                source={source}
                catalogRevision={catalogRevision}
                targetLabel={targetLabel}
                onSaved={onSaved}
              />
            ),
          },
          {
            key: "strategies",
            label: "调度策略",
            children: (
              <WorkerStrategyCatalog
                source={source}
                onChanged={() => setCatalogRevision((value) => value + 1)}
              />
            ),
          },
        ]}
      />
    </article>
  );
}
