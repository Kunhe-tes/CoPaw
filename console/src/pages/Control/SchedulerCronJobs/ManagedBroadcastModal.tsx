import { useCallback, useRef, useState } from "react";
import { Alert, Space, Typography } from "antd";
import {
  Button,
  InputNumber,
  Modal,
  Switch,
  Table,
} from "@agentscope-ai/design";
import { TenantSelector } from "@/components/TenantSelector";
import { schedulerCronApi } from "@/api/modules/schedulerCron";
import type {
  ManagedBroadcastRequest,
  ManagedBroadcastTask,
  ManagedCronContext,
  ManagedJob,
} from "@/api/types/schedulerCron";
import type { TenantSourceInfo } from "@/api/modules/userInfo";
import { failureMessage, RequestIdentity } from "./helpers";
import { useManagedPanel } from "./useManagedPanel";
import styles from "../CronJobForm/index.module.less";

const unfinished = (task: { task: ManagedBroadcastTask | null }) =>
  Boolean(task.task && ["queued", "running"].includes(task.task.status));
interface Props {
  context: ManagedCronContext;
  job: ManagedJob;
  onClose: () => void;
  syncTaskId?: string;
}

/** 分发只决定接收人与散列，调度三态在另一个弹窗管理。 */
export function ManagedBroadcastModal({
  context,
  job,
  onClose,
  syncTaskId,
}: Props) {
  const [tenants, setTenants] = useState<string[]>([]);
  const [profiles, setProfiles] = useState<TenantSourceInfo[]>([]);
  const [offset, setOffset] = useState(job.enable_offset ?? true);
  const [hours, setHours] = useState(job.offset_window_hours ?? 4);
  const [sending, setSending] = useState(false);
  const [attempted, setAttempted] = useState(false);
  const request = useRef(new RequestIdentity());
  const taskId = useRef<string | null>(null);
  const load = useCallback(async (): Promise<{
    task: ManagedBroadcastTask | null;
  }> => {
    const selectedTaskId = syncTaskId ?? taskId.current;
    const current = selectedTaskId
      ? { task: { task_id: selectedTaskId } }
      : await schedulerCronApi.currentBroadcast(context, job.id);
    if (!current.task) return { task: null };
    const first = await schedulerCronApi.broadcastTask(
      context,
      job.id,
      current.task.task_id,
    );
    const results = [...(first.results ?? [])];
    let cursor = first.next_cursor;
    const seen = new Set<string>();
    while (cursor) {
      if (seen.has(cursor)) throw new Error("分发结果游标重复，请刷新后重试");
      seen.add(cursor);
      const page = await schedulerCronApi.broadcastTask(
        context,
        job.id,
        first.task_id,
        cursor,
      );
      results.push(...(page.results ?? []));
      cursor = page.next_cursor;
    }
    return { task: { ...first, results } };
  }, [context, job.id, syncTaskId]);
  const panel = useManagedPanel(load, unfinished);
  const task = panel.value?.task;
  const locked = Boolean(task) || attempted;
  const finished = Boolean(task && !unfinished({ task }));
  const showRound = (result: ManagedBroadcastTask) => {
    if (!panel.alive.current) return;
    request.current.reset();
    taskId.current = result.task_id;
    panel.replaceValue({ task: result });
    void panel.reload();
  };
  const submit = async () => {
    if (!panel.alive.current || sending) return;
    setSending(true);
    try {
      const profilesByTenant = new Map(
        profiles.map((profile) => [profile.tenant_id, profile]),
      );
      const body = {
        expected_definition_version: job.definition_version,
        targets: tenants.map((id) => {
          const profile = profilesByTenant.get(id);
          return {
            tenant_id: id,
            tenant_name: profile?.tenant_name,
            bbk_id: profile?.bbk_id,
            agent_id: context.agent_id,
          };
        }),
        enable_offset: offset,
        offset_window_hours: hours,
      };
      const requestBody: ManagedBroadcastRequest = {
        ...body,
        request_id: request.current.for(body),
      };
      setAttempted(true);
      const result = await schedulerCronApi.broadcast(
        context,
        job.id,
        requestBody,
      );
      showRound(result);
    } catch (failure) {
      if (panel.alive.current) panel.setError(failureMessage(failure));
    } finally {
      if (panel.alive.current) setSending(false);
    }
  };
  const retryFailed = async () => {
    if (!task || !finished || !task.failed_count || sending || panel.loading)
      return;
    setSending(true);
    try {
      const requestId = request.current.for({ retryTaskId: task.task_id });
      showRound(
        await schedulerCronApi.retryBroadcast(
          context,
          job.id,
          task.task_id,
          requestId,
        ),
      );
    } catch (failure) {
      if (panel.alive.current) panel.setError(failureMessage(failure));
    } finally {
      if (panel.alive.current) setSending(false);
    }
  };
  const newRound = () => {
    request.current.reset();
    taskId.current = null;
    panel.setValue({ task: null });
    setAttempted(false);
    panel.setError(null);
  };
  return (
    <Modal
      open
      title={syncTaskId ? "子任务同步进度" : "广播到租户"}
      width={800}
      onCancel={onClose}
      footer={
        <Space wrap>
          <Button onClick={() => void panel.reload()} loading={panel.loading}>
            刷新进度
          </Button>
          {!syncTaskId && finished && (
            <Button disabled={panel.loading || sending} onClick={newRound}>
              新一轮分发
            </Button>
          )}
          {!syncTaskId && finished && Boolean(task?.failed_count) && (
            <Button
              type="primary"
              loading={sending}
              disabled={panel.loading}
              onClick={() => void retryFailed()}
            >
              重新分发失败项
            </Button>
          )}
          {!syncTaskId && (
            <Button
              type="primary"
              loading={sending && !task}
              disabled={!panel.value || Boolean(task)}
              onClick={() => void submit()}
            >
              开始分发
            </Button>
          )}
        </Space>
      }
    >
      <Space direction="vertical" style={{ width: "100%" }}>
        <Typography.Text>任务：{job.name}</Typography.Text>
        {!syncTaskId && (
          <Alert
            type="info"
            message="未选择接收人时，只调整已有子任务的散列时间。"
          />
        )}
        {panel.error && <Alert type="error" showIcon message={panel.error} />}
        {!syncTaskId && (
          <fieldset
            disabled={locked || sending}
            style={{ border: 0, padding: 0, margin: 0 }}
          >
            <TenantSelector
              selectedTenantIds={tenants}
              onChange={(ids) => {
                if (!locked) setTenants(ids);
              }}
              onSelectionInfoChange={(items) => {
                if (!locked) setProfiles(items);
              }}
              excludeTenantId={context.tenant_id}
            />
            <div className={styles.broadcastOffsetControls}>
              <span>散列时间</span>
              <Switch
                checked={offset}
                disabled={locked || sending}
                onChange={setOffset}
              />
              <InputNumber
                min={0}
                max={24}
                value={hours}
                disabled={!offset || locked || sending}
                onChange={(value) => setHours(Number(value ?? 0))}
              />
              <span>小时</span>
            </div>
          </fieldset>
        )}
        {task && (
          <>
            <Typography.Text>
              {syncTaskId ? "同步" : "分发"} {task.task_id} · {task.status} ·
              成功 {task.success_count} / 失败 {task.failed_count} / 待处理{" "}
              {task.pending_count} · 平台同步 {task.sync_status}
            </Typography.Text>
            {task.error_code && (
              <Alert type="warning" message={task.error_code} />
            )}
            <Table
              size="small"
              rowKey={(row) => `${row.tenant_id}:${row.agent_id}:${row.job_id}`}
              dataSource={task.results ?? []}
              pagination={{ defaultPageSize: 10, showSizeChanger: true }}
              scroll={{ x: 750 }}
              columns={[
                { title: "用户", dataIndex: "tenant_id" },
                { title: "Agent", dataIndex: "agent_id" },
                { title: "子任务", dataIndex: "job_id" },
                { title: "状态", dataIndex: "status" },
                { title: "处理", dataIndex: "operation" },
                { title: "提前分钟", dataIndex: "offset_minutes" },
                {
                  title: "告警 / 错误",
                  render: (_, row) => row.error_code || row.warning || "—",
                },
              ]}
            />
          </>
        )}
      </Space>
    </Modal>
  );
}
