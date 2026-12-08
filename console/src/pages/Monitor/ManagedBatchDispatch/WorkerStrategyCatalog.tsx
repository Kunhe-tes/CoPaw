import { useCallback, useState } from "react";
import {
  Alert,
  Button,
  Empty,
  Modal,
  Popconfirm,
  Select,
  Space,
  Spin,
  Tag,
  Tooltip,
  message,
} from "antd";
import {
  managedBatchBoard,
  type WorkerStrategyCreate,
  type WorkerStrategyRecord,
} from "../../../api/modules/managedBatchBoard";
import { useBoardResource } from "./useBoardResource";
import WorkerStrategyDetails from "./WorkerStrategyDetails";
import WorkerStrategyForm from "./WorkerStrategyForm";
import styles from "./workers.module.less";

export default function WorkerStrategyCatalog({
  source,
  onChanged,
}: {
  source: string;
  onChanged: () => void;
}) {
  const [refresh, setRefresh] = useState(0);
  const [selected, setSelected] = useState("");
  const [editor, setEditor] = useState<{ strategy?: WorkerStrategyRecord }>();
  const [saving, setSaving] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const load = useCallback(
    (signal: AbortSignal) => {
      void refresh;
      return managedBatchBoard.workerStrategies(source, signal);
    },
    [source, refresh],
  );
  const resource = useBoardResource(load);
  const catalog = resource.value;
  const current =
    catalog?.items.find((item) => item.strategy_id === selected) ??
    catalog?.items[0];
  const reload = () => setRefresh((value) => value + 1);
  const save = async (draft: WorkerStrategyCreate) => {
    if (!catalog?.editable || saving || !editor) return;
    setSaving(true);
    try {
      const result = editor.strategy
        ? await managedBatchBoard.updateWorkerStrategy(
            source,
            draft,
            editor.strategy.revision,
          )
        : await managedBatchBoard.createWorkerStrategy(source, draft);
      setSelected(result.strategy_id);
      setEditor(undefined);
      reload();
      onChanged();
      message.success("调度策略已保存");
    } finally {
      setSaving(false);
    }
  };
  const remove = async (strategy: WorkerStrategyRecord) => {
    if (!catalog?.editable || deleting) return;
    setDeleting(true);
    try {
      await managedBatchBoard.deleteWorkerStrategy(source, strategy);
      setSelected("");
      reload();
      onChanged();
      message.success("调度策略已删除");
    } catch (error) {
      const code = error instanceof Error ? error.message : "";
      if (code === "worker_strategy_in_use") {
        message.error("策略正在被模型配置引用，请先解除引用再删除。");
      } else if (code === "worker_strategy_revision_conflict") {
        message.error("策略已被修改，请核对最新版本后重试。");
        reload();
      } else {
        message.error("删除策略失败，请重试。");
      }
    } finally {
      setDeleting(false);
    }
  };

  return (
    <Spin spinning={resource.loading}>
      {resource.error && (
        <Alert
          type="error"
          showIcon
          message="策略列表加载失败"
          action={
            <Button size="small" onClick={reload}>
              重试
            </Button>
          }
        />
      )}
      {catalog && (
        <>
          <div className={styles.policyToolbar}>
            {current && (
              <Space wrap>
                <Select
                  aria-label="调度策略"
                  value={current.strategy_id}
                  options={catalog.items.map((item) => ({
                    value: item.strategy_id,
                    label: item.strategy_id,
                  }))}
                  onChange={setSelected}
                  className={styles.policyPicker}
                  disabled={deleting}
                />
                <Tag color={current.enabled ? "green" : undefined}>
                  {current.enabled ? "启用" : "停用"}
                </Tag>
              </Space>
            )}
            <Space wrap>
              <Button onClick={reload} disabled={saving || deleting}>
                刷新策略
              </Button>
              {/* 入口始终展示：无管理员权限时禁用并说明，避免看起来没有维护入口。 */}
              <Tooltip
                title={
                  catalog.editable
                    ? undefined
                    : "需要任务管理权限才能维护调度策略"
                }
              >
                <Space wrap>
                  <Button
                    type="primary"
                    disabled={!catalog.editable || saving}
                    onClick={() => setEditor({})}
                  >
                    添加策略
                  </Button>
                  {current && (
                    <>
                      <Button
                        disabled={!catalog.editable || deleting}
                        onClick={() => setEditor({ strategy: current })}
                      >
                        编辑策略
                      </Button>
                      <Popconfirm
                        title={`删除策略「${current.strategy_id}」？`}
                        okText="删除"
                        cancelText="取消"
                        onConfirm={() => remove(current)}
                      >
                        <Button
                          danger
                          loading={deleting}
                          disabled={
                            !catalog.editable ||
                            current.strategy_id === "default"
                          }
                        >
                          删除策略
                        </Button>
                      </Popconfirm>
                    </>
                  )}
                </Space>
              </Tooltip>
            </Space>
          </div>
          {current ? (
            <>
              {current.description && (
                <p className={styles.policyIdentity}>{current.description}</p>
              )}
              <WorkerStrategyDetails strategy={current} />
            </>
          ) : (
            <Empty description="暂无调度策略" />
          )}
        </>
      )}
      {editor && (
        <Modal
          open
          title={editor.strategy ? "编辑调度策略" : "添加调度策略"}
          width={720}
          style={{ top: 24 }}
          footer={null}
          closable={!saving}
          maskClosable={!saving}
          keyboard={!saving}
          onCancel={() => setEditor(undefined)}
        >
          <p className={styles.policyNotice}>
            调度策略供各渠道的模型配置使用。
          </p>
          <WorkerStrategyForm
            saving={saving}
            strategy={editor.strategy}
            onSave={save}
          />
        </Modal>
      )}
    </Spin>
  );
}
