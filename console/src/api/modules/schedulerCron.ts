import { request } from "../request";
import type {
  ManagedBatchDeleteResult,
  ManagedBroadcastRequest,
  ManagedBroadcastTask,
  ManagedChild,
  ManagedCronContext,
  ManagedCronSpec,
  ManagedDispatchMode,
  ManagedDispatchState,
  ManagedExecution,
  ManagedJob,
  ManagedJobDetail,
  ManagedOperation,
  ManagedPage,
  ManagedSelectedChild,
  ManagedRunDateRange,
  ManagedRecheck,
  ManagedRecheckView,
  ManagedTempPushResult,
} from "../types/schedulerCron";

const ROOT = "/scheduler/cron/jobs";
const jobPath = (id: string) => `${ROOT}/${encodeURIComponent(id)}`;
const SPEC_FIELDS = new Set([
  "name",
  "enabled",
  "schedule",
  "task_type",
  "text",
  "skill_ids",
  "workflow_binding_id",
  "model_slot",
  "request",
  "dispatch",
  "runtime",
  "meta",
  "tenant_id",
  "source_id",
  "scope_id",
  "tenant_name",
  "bbk_id",
  "plan_id",
  "run_date_range",
  "recheck",
  "dependencies",
  "dependency_poll_interval_seconds",
  "dependency_max_wait_seconds",
]);

function definitionOnly(spec: ManagedCronSpec): ManagedCronSpec {
  return Object.fromEntries(
    Object.entries(spec).filter(([key]) => SPEC_FIELDS.has(key)),
  ) as ManagedCronSpec;
}

/** 只改变目标定位字段，绝不从任务记录推导操作者或 manager 角色。 */
export function targetManagedContext(
  context: ManagedCronContext,
  target: Pick<ManagedCronContext, "tenant_id" | "source_id" | "agent_id">,
): ManagedCronContext {
  return {
    ...context,
    tenant_id: target.tenant_id,
    source_id: target.source_id,
    agent_id: target.agent_id,
  };
}

function headers(context: ManagedCronContext): HeadersInit {
  return {
    "X-User-Id": context.actor_id,
    "X-Tenant-Id": context.tenant_id,
    "X-Source-Id": context.source_id,
    "X-Agent-Id": context.agent_id,
    "X-Scope-Id": `${context.tenant_id}-${context.source_id}`,
  };
}

function call<T>(
  context: ManagedCronContext,
  path: string,
  options: RequestInit = {},
): Promise<T> {
  // 认证凭据仍由统一请求层实时构建，不把旧 token 固定到上下文快照。
  return request<T>(path, { ...options, headers: headers(context) });
}

function write<T>(
  context: ManagedCronContext,
  path: string,
  method: string,
  body: unknown,
): Promise<T> {
  return call<T>(context, path, { method, body: JSON.stringify(body) });
}

async function allPages<T>(
  context: ManagedCronContext,
  path: string,
  signal?: AbortSignal,
): Promise<T[]> {
  const items: T[] = [];
  const seen = new Set<string>();
  let cursor: string | null | undefined;
  do {
    if (signal?.aborted) throw new DOMException("Task read cancelled", "AbortError");
    const url = new URLSearchParams({ limit: "200" });
    if (cursor) url.set("cursor", cursor);
    const page = await call<ManagedPage<T>>(
      context,
      `${path}${path.includes("?") ? "&" : "?"}${url}`,
      { signal },
    );
    if (signal?.aborted) throw new DOMException("Task read cancelled", "AbortError");
    items.push(...page.items);
    cursor = page.next_cursor;
    if (cursor && seen.has(cursor))
      throw new Error("新版任务分页游标重复，请刷新后重试");
    if (cursor) seen.add(cursor);
  } while (cursor);
  return items;
}

const BATCH_RUN_ERRORS: Record<string, string> = {
  cron_job_not_found: "父任务不存在、已删除或无权操作",
  cron_batch_run_requires_parent: "请选择批调度父任务",
  job_not_in_batch_mode: "任务尚未开启批调度",
  batch_paused: "批入口已暂停",
  job_outside_date_range: "当前日期不在任务可执行区间",
  job_not_eligible: "当前没有符合条件的批成员",
  job_not_ready: "任务尚未就绪",
  cron_broadcast_in_progress: "子任务分发中，请在分发结束后重试",
  cron_batch_delete_in_progress: "子任务删除中，请在删除处理结束后重试",
  cron_managed_runtime_not_ready: "Scheduler 后台未就绪",
  cron_batch_run_unavailable: "批调度服务暂不可用",
  cron_dependency_not_ready: "任务依赖尚未就绪",
  cron_dependency_reference_unavailable: "任务引用的依赖已停用或不可用",
  cron_batch_manager_required: "需要任务管理权限",
};

export function batchRunMessage(error: unknown): string {
  const data =
    error && typeof error === "object" && "data" in error ? error.data : null;
  const detail =
    data && typeof data === "object" && "detail" in data ? data.detail : null;
  if (
    detail &&
    typeof detail === "object" &&
    "code" in detail &&
    detail.code === "cron_batch_already_active"
  ) {
    const id =
      "batch_id" in detail && typeof detail.batch_id === "string"
        ? detail.batch_id
        : "";
    return `该父任务已有未结束批次${id ? `（${id}）` : ""}`;
  }
  const message = error instanceof Error ? error.message : "新版任务请求失败";
  return BATCH_RUN_ERRORS[message] ?? message;
}

/** 新任务协议独立封装，失败只抛错，不调用 SWE 旧任务写接口。 */
export const schedulerCronApi = {
  listRechecks: (
    context: ManagedCronContext,
    view: ManagedRecheckView,
    cursor?: string,
    signal?: AbortSignal,
  ) => {
    const query = new URLSearchParams({ view, limit: "20" });
    if (cursor) query.set("cursor", cursor);
    return call<ManagedPage<ManagedRecheck>>(
      context,
      `/scheduler/cron/rechecks?${query}`,
      { signal },
    );
  },
  listAll: (
    context: ManagedCronContext,
    options: { includeDeleted?: boolean; signal?: AbortSignal } = {},
  ) =>
    allPages<ManagedJob>(
      context,
      `${ROOT}?include_deleted=${Boolean(options.includeDeleted)}`,
      options.signal,
    ),
  detail: (context: ManagedCronContext, id: string, includeDeleted = false) =>
    call<ManagedJobDetail>(
      context,
      `${jobPath(id)}?include_deleted=${includeDeleted}`,
    ),
  create: (
    context: ManagedCronContext,
    spec: ManagedCronSpec,
    requestId: string,
    mode: ManagedDispatchMode = "ordinary",
  ) => {
    return write<{ operation: ManagedOperation }>(context, ROOT, "POST", {
      request_id: requestId,
      spec: definitionOnly(spec),
      dispatch_state: mode,
    });
  },
  update: (
    context: ManagedCronContext,
    id: string,
    spec: ManagedCronSpec,
    version: number,
    requestId: string,
    group?: {
      sync_children: boolean;
      expected_management_version?: number;
    },
  ) =>
    write<{ operation: ManagedOperation }>(context, jobPath(id), "PUT", {
      request_id: requestId,
      expected_definition_version: version,
      spec: definitionOnly(spec),
      ...group,
    }),
  remove: (
    context: ManagedCronContext,
    id: string,
    version: number,
    requestId: string,
  ) =>
    write<{ operation: ManagedOperation }>(context, jobPath(id), "DELETE", {
      request_id: requestId,
      expected_definition_version: version,
    }),
  setEnabled: (
    context: ManagedCronContext,
    id: string,
    enabled: boolean,
    version: number,
    requestId: string,
  ) =>
    write<{ operation: ManagedOperation }>(
      context,
      `${jobPath(id)}/enabled`,
      "PUT",
      { request_id: requestId, enabled, expected_management_version: version },
    ),
  markRead: (context: ManagedCronContext, id: string, requestId: string) =>
    write<{ operation: ManagedOperation }>(
      context,
      `${jobPath(id)}/read`,
      "POST",
      { request_id: requestId },
    ),
  run: (
    context: ManagedCronContext,
    id: string,
    version: number,
    requestId: string,
    ignoreDependencies = false,
  ) =>
    write<{ execution: ManagedExecution; reused: boolean }>(
      context,
      `${jobPath(id)}/run`,
      "POST",
      {
        request_id: requestId,
        expected_definition_version: version,
        ...(ignoreDependencies ? { ignore_dependencies: true } : {}),
      },
    ),
  runBatch: (context: ManagedCronContext, id: string, ignoreDependencies = false) =>
    write<{
      batch_id: string;
      enqueued_intents: number;
      dependency_forced_by?: string;
    }>(
      context,
      "/scheduler/external/cron/batch/run",
      "POST",
      { jobId: id, ...(ignoreDependencies ? { ignore_dependencies: true } : {}) },
    ),
  pushTemp: (context: ManagedCronContext, id: string, requestId: string) =>
    write<ManagedTempPushResult>(
      context,
      "/scheduler/cron/temp-queue/items",
      "POST",
      {
        request_id: requestId,
        tenant_id: context.tenant_id,
        source_id: context.source_id,
        agent_id: context.agent_id,
        job_id: id,
      },
    ),
  execution: (context: ManagedCronContext, id: string, executionId: string) =>
    call<ManagedExecution>(
      context,
      `${jobPath(id)}/executions/${encodeURIComponent(executionId)}`,
    ),
  operation: (context: ManagedCronContext, id: string, operationId: string) =>
    call<ManagedOperation>(
      context,
      `${jobPath(id)}/operations/${encodeURIComponent(operationId)}`,
    ),
  pending: (context: ManagedCronContext, id: string) =>
    call<{ operation: ManagedOperation | null }>(
      context,
      `${jobPath(id)}/operations/pending`,
    ),
  retry: (context: ManagedCronContext, id: string, operationId: string) =>
    call<{ operation: ManagedOperation }>(
      context,
      `${jobPath(id)}/operations/${encodeURIComponent(operationId)}/retry`,
      { method: "POST" },
    ),
  pause: (
    context: ManagedCronContext,
    id: string,
    version: number,
    requestId: string,
  ) =>
    write<{ operation: ManagedOperation }>(
      context,
      `${jobPath(id)}/pause`,
      "POST",
      { request_id: requestId, expected_definition_version: version },
    ),
  setDateRange: (
    context: ManagedCronContext,
    id: string,
    period: ManagedRunDateRange | null,
    version: number,
    requestId: string,
  ) =>
    write<{ operation: ManagedOperation }>(
      context,
      `${jobPath(id)}/run-date-range`,
      "PUT",
      {
        request_id: requestId,
        expected_management_version: version,
        run_date_range: period,
      },
    ),
  broadcast: (
    context: ManagedCronContext,
    id: string,
    body: ManagedBroadcastRequest,
  ) =>
    write<ManagedBroadcastTask>(
      context,
      `${jobPath(id)}/broadcast`,
      "POST",
      body,
    ),
  currentBroadcast: (context: ManagedCronContext, id: string) =>
    call<{ task: ManagedBroadcastTask | null }>(
      context,
      `${jobPath(id)}/broadcast/tasks/current?limit=200`,
    ),
  retryBroadcast: (
    context: ManagedCronContext,
    id: string,
    taskId: string,
    requestId: string,
  ) =>
    write<ManagedBroadcastTask>(
      context,
      `${jobPath(id)}/broadcast/tasks/${encodeURIComponent(taskId)}/retry`,
      "POST",
      { request_id: requestId },
    ),
  broadcastTask: (
    context: ManagedCronContext,
    id: string,
    taskId: string,
    cursor?: string,
  ) =>
    call<ManagedBroadcastTask>(
      context,
      `${jobPath(id)}/broadcast/tasks/${encodeURIComponent(taskId)}?limit=200${
        cursor ? `&cursor=${encodeURIComponent(cursor)}` : ""
      }`,
    ),
  dispatchState: (context: ManagedCronContext, id: string) =>
    call<ManagedDispatchState>(context, `${jobPath(id)}/dispatch-state`),
  setBatchWorkerRatio: (
    context: ManagedCronContext,
    id: string,
    ratio: number,
  ) =>
    write<{ batch_worker_ratio: number }>(
      context,
      `${jobPath(id)}/batch-dispatch/worker-ratio`,
      "PUT",
      { ratio },
    ),
  setBatchFollowLevel: (
    context: ManagedCronContext,
    id: string,
    level: number,
  ) =>
    write<{ batch_follow_level: number }>(
      context,
      `${jobPath(id)}/batch-dispatch/follow`,
      "PUT",
      { level },
    ),
  setDispatchState: (
    context: ManagedCronContext,
    id: string,
    mode: ManagedDispatchMode,
    version: number,
    requestId: string,
  ) =>
    write<ManagedDispatchState>(
      context,
      `${jobPath(id)}/dispatch-state`,
      "PUT",
      { request_id: requestId, state: mode, expected_version: version },
    ),
  priority: (context: ManagedCronContext, id: string) =>
    call<{
      priority: { user_ids: string[]; branch_ids: string[] };
      management_version: number;
    }>(context, `${jobPath(id)}/batch-dispatch/priority`),
  setPriority: (
    context: ManagedCronContext,
    id: string,
    users: string[],
    branches: string[],
    version: number,
    requestId: string,
  ) =>
    write<{ operation: ManagedOperation }>(
      context,
      `${jobPath(id)}/batch-dispatch/priority`,
      "PUT",
      {
        request_id: requestId,
        expected_management_version: version,
        user_ids: users,
        branch_ids: branches,
      },
    ),
  childrenPreview: (context: ManagedCronContext, id: string) =>
    call<ManagedPage<ManagedChild>>(
      context,
      `${jobPath(id)}/broadcast/children?include_deleted=false&limit=1`,
    ),
  childrenAll: (
    context: ManagedCronContext,
    id: string,
    includeDeleted = false,
    signal?: AbortSignal,
  ) =>
    allPages<ManagedChild>(
      context,
      `${jobPath(id)}/broadcast/children?include_deleted=${includeDeleted}`,
      signal,
    ),
  childrenDelete: (
    context: ManagedCronContext,
    id: string,
    items: ManagedSelectedChild[],
    requestId: string,
  ) =>
    write<ManagedBatchDeleteResult>(
      context,
      `${jobPath(id)}/broadcast/children/batch-delete`,
      "POST",
      { request_id: requestId, items },
    ),
  childrenDeleteAll: (
    context: ManagedCronContext,
    id: string,
    items: ManagedSelectedChild[],
    requestId: string,
  ) =>
    write<ManagedBatchDeleteResult>(
      context,
      `${jobPath(id)}/broadcast/children/delete-all`,
      "POST",
      { request_id: requestId, items },
    ),
  currentChildrenDeletion: (context: ManagedCronContext, id: string) =>
    call<{ task: ManagedBatchDeleteResult | null }>(
      context,
      `${jobPath(id)}/broadcast/children/batch-delete/tasks/current`,
    ),
  childrenDeletion: (
    context: ManagedCronContext,
    id: string,
    operationId: string,
  ) =>
    call<ManagedBatchDeleteResult>(
      context,
      `${jobPath(
        id,
      )}/broadcast/children/batch-delete/tasks/${encodeURIComponent(
        operationId,
      )}`,
    ),
  retryChildrenDeletion: (
    context: ManagedCronContext,
    id: string,
    operationId: string,
  ) =>
    write<ManagedBatchDeleteResult>(
      context,
      `${jobPath(
        id,
      )}/broadcast/children/batch-delete/tasks/${encodeURIComponent(
        operationId,
      )}/retry`,
      "POST",
      {},
    ),
  childrenRun: (
    context: ManagedCronContext,
    id: string,
    items: ManagedSelectedChild[],
    requestId: string,
  ) =>
    write<{
      results: {
        status: string;
        error_code?: string;
        execution?: ManagedExecution;
      }[];
      failed_count: number;
    }>(context, `${jobPath(id)}/broadcast/children/actions`, "POST", {
      request_id: requestId,
      action: "run",
      items,
    }),
};
