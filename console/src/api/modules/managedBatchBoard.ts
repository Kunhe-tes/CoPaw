import { request } from "../request";
import type {
  CronDispatchCapacityItem,
  CronDispatchPolicyItem,
  CronDispatchWorkersResponse,
} from "./monitor";

export interface WorkerPolicyWindow {
  start_time: string;
  end_time: string;
  strategy_id: string;
}

export interface WorkerPolicyUpdate {
  default_strategy_id: string;
  strategy_schedule: WorkerPolicyWindow[];
  revision: string;
}

export interface WorkerPolicySettings extends WorkerPolicyUpdate {
  enabled: boolean;
  editable: boolean;
  checked_at: string;
  strategies: WorkerStrategyOption[];
  active_strategy: WorkerStrategyDetails;
}

export interface WorkerStrategyDetails {
  strategy_id: string;
  min_workers: number;
  baseline_workers: number;
  max_workers: number;
  adjust_interval_seconds: number;
  feedback_window_seconds: number;
  stale_execution_seconds: number;
  error_rate_rules: {
    min_error_rate?: number | string;
    max_error_rate?: number | string | null;
    operation?: string;
    value?: number | string;
    reason?: string;
  }[];
}

export interface WorkerStrategyOption {
  strategy_id: string;
  description: string | null;
}

export interface WorkerStrategyRecord
  extends WorkerStrategyDetails,
    WorkerStrategyOption {
  enabled: boolean;
  revision: string;
}

export type WorkerStrategyOperation =
  | "hold"
  | "add"
  | "subtract"
  | "multiply"
  | "divide"
  | "set";

export interface WorkerStrategyCreate
  extends Omit<WorkerStrategyDetails, "error_rate_rules"> {
  description: string;
  error_rate_rules: {
    min_error_rate: number;
    max_error_rate: number | null;
    operation: WorkerStrategyOperation;
    value: number;
    reason: string;
  }[];
}

export interface ManagedBatch {
  batch_id: string;
  origin?: "cron" | "temp_queue";
  cancelable?: boolean;
  tenant_id: string;
  source_id: string;
  agent_id: string;
  job_id: string;
  job_name: string | null;
  status: string;
  member_count: number;
  done_count: number;
  failed_count: number;
  success_count?: number;
  skipped_count?: number;
  provider_id?: string | null;
  model_id?: string | null;
  dispatch_paused?: boolean;
  batch_paused?: boolean;
  batch_follow_level?: number | null;
  batch_worker_ratio?: number | null;
  batch_worker_ratio_editable?: boolean;
  dependency_status?: "waiting" | "ready" | "exhausted" | null;
  dependency_ready_at?: string | null;
  dependency_next_check_at?: string | null;
  lock_owner?: string | null;
  active_count: number;
  waiting_count: number;
  completion_rate: number | null;
  logical_fire_at: string;
  physical_fire_at: string;
  created_at: string;
  started_at?: string | null;
  first_finished_at?: string | null;
  finished_at?: string | null;
}
export interface ManagedBatchMember {
  member_id: string;
  execution_id: string;
  trace_id?: string | null;
  tenant_id: string;
  agent_id: string;
  job_id: string;
  job_name: string | null;
  business_attempt: number;
  member_role: string;
  member_order: number;
  status: string;
  settled_status: string | null;
  error_code: string | null;
  settled_error_code: string | null;
  error_message?: string;
  error_type?: string | null;
  provider_id: string;
  model_id: string;
  definition_version: number;
  current_definition_version: number;
  dispatch_attempt: number;
  actor_id: string;
  management_status: string;
  dispatch_state: string;
  bbk_id: string | null;
  not_before_at: string | null;
  accepted_at: string | null;
  started_at: string | null;
  finished_at: string | null;
  settled_at: string | null;
  dispatch_priority: Record<string, unknown> | null;
  viewer_heat_score: number | null;
}

export type ReportPoolReportStatus =
  | "queued"
  | "dispatching"
  | "running"
  | "success"
  | "failed"
  | "skipped";

/** 列表服务端筛选状态：dispatching/running 统一用 in_progress。 */
export type ReportPoolReportFilterStatus =
  | "queued"
  | "in_progress"
  | "success"
  | "failed"
  | "skipped";

export type ReportPoolSortField = "started_at" | "finished_at";
export type ReportPoolSortOrder = "asc" | "desc";

export interface ReportPoolHistoryItem {
  report_task_id: number;
  enqueue_id: number;
  task_id: string | null;
  attempt: number;
  attempt_index: number;
  retry_kind?: "auto" | "manual" | "rerun" | string | null;
  status: ReportPoolReportStatus;
  error_type?: string | null;
  error_reason: string | null;
  error_source?: "subtask" | "pool" | null;
  started_at: string | null;
  finished_at: string | null;
  report_url: string | null;
}

export interface ReportPoolReport {
  report_task_id: number;
  enqueue_id: number;
  task_id: string | null;
  sap_id: string;
  trace_id: string;
  job_id: string;
  main_job_id: string | null;
  custuid: string;
  cust_nm: string | null;
  skill_id: string;
  skill_name?: string | null;
  job_level: number | null;
  status: ReportPoolReportStatus;
  attempt: number;
  attempt_index: number;
  retry_count: number;
  rerun_count: number;
  retryable: boolean;
  rerunnable: boolean;
  skippable: boolean;
  error_type?: string | null;
  error_reason: string | null;
  error_source?: "subtask" | "pool" | null;
  enqueue_time: string | null;
  not_before_at: string | null;
  started_at: string | null;
  finished_at: string | null;
  report_url: string | null;
  history: ReportPoolHistoryItem[];
}

export interface ReportPoolFailureSummary {
  total: number;
  types: { type: string | null; label: string; count: number }[];
}

export interface ReportPoolReportsResponse {
  items: ReportPoolReport[];
  total: number;
  page: number;
  page_size: number;
  failure_summary: ReportPoolFailureSummary;
}

export interface ReportPoolReportHistoryResponse {
  items: ReportPoolHistoryItem[];
}

export type ReportPoolMemberStatus =
  | "no_report"
  | "skipped"
  | "running"
  | "failed"
  | "success";

export interface ReportPoolStatusTarget {
  sapId: string;
  traceId: string;
  jobId: string;
}

export interface ReportPoolStatusesResponse {
  items: Array<ReportPoolStatusTarget & { status: ReportPoolMemberStatus }>;
}

export interface ReportPoolRetryResponse {
  queued: number;
  skipped: number;
  reasons: Record<string, number>;
}
export type ReportPoolBatchRetryRequest =
  | { sourceId: string; sapId: string; batchId: string }
  | { sourceId: string; sapId: string; traceId: string; jobId: string };
export interface ReportPoolWorkerOccupant {
  id: number;
  task_id?: string | null;
  sap_id: string;
  source_id: string;
  job_id: string;
  trace_id: string;
  skill_id: string;
  custuid: string;
  cust_name: string | null;
  status: "dispatching" | "running";
  retry_kind: "auto" | "manual" | "rerun";
  attempt: number;
  attempt_index?: number;
  retry_count?: number;
  job_level?: number | null;
  enqueue_time: string | null;
  not_before_at: string | null;
  started_at: string | null;
}
export interface ReportPoolSkillStats {
  skill_id: string;
  queued: number;
  in_progress: number;
  success: number;
  failed: number;
  skipped: number;
  paused?: boolean;
}
export interface ReportPoolJobStat {
  main_job_id: string;
  queued: number;
  in_progress: number;
  success: number;
  failed: number;
  skipped: number;
}
export interface ReportPoolSkillStatsResponse {
  source_id?: string;
  skill_stats: ReportPoolSkillStats[];
  skill_names?: Record<string, string>;
  skills?: string[];
}
export interface ReportPoolJobStatsResponse {
  source_id?: string;
  job_stats: ReportPoolJobStat[];
}
export interface ReportPoolPauseStatus {
  source_id?: string;
  all_paused: boolean;
  skill_paused?: boolean | null;
  paused: boolean;
}
export interface ReportPoolOccupantsResponse {
  source_id?: string;
  occupants: ReportPoolWorkerOccupant[];
  total: number;
  page: number;
  page_size: number;
  skills: string[];
  skill_names?: Record<string, string>;
}
export interface ReportPoolCapacityResponse {
  source_id?: string;
  current_capacity: CronDispatchCapacityItem | null;
  capacity_events: CronDispatchCapacityItem[];
  capacity_events_total: number;
  capacity_page: number;
  capacity_page_size: number;
}
export type ReportPoolBatchScope =
  | {
      sourceId: string;
      scope: "member";
      sapId: string;
      traceId: string;
      jobId: string;
    }
  | {
      sourceId: string;
      scope: "skill";
      skillId: string;
      startTime: string;
      endTime: string;
    }
  | {
      sourceId: string;
      scope: "job";
      mainJobId: string;
      startTime: string;
      endTime: string;
    };
export type ReportPoolSourceBatchScope = {
  sourceId: string;
  scope: "source";
  startTime: string;
  endTime: string;
};
export interface ReportPoolCancelResponse {
  cancelled: number;
  skipped: number;
  reasons: Record<string, number>;
}
export interface ReportPoolSkipResponse {
  skipped: number;
  reasons: Record<string, number>;
  queued?: number;
  cancelled?: number;
}
export interface ReportPoolReportQuery {
  custUid?: string;
  status?: ReportPoolReportFilterStatus;
  sortBy?: ReportPoolSortField;
  sortOrder?: ReportPoolSortOrder;
  page?: number;
  pageSize?: number;
}

export interface ReportPoolSkillTask {
  id: number;
  custuid: string;
  cust_name: string | null;
  sap_id: string;
  status: ReportPoolReport["status"];
  attempt: number;
  enqueue_time: string | null;
  started_at: string | null;
  finished_at: string | null;
}

export interface ReportPoolWorkersResponse {
  occupants: ReportPoolWorkerOccupant[];
  total: number;
  page: number;
  page_size: number;
  current_capacity: CronDispatchCapacityItem | null;
  capacity_events: CronDispatchCapacityItem[];
  capacity_events_total: number;
  capacity_page: number;
  capacity_page_size: number;
  policy: CronDispatchPolicyItem | null;
  skills: string[];
  skill_names?: Record<string, string>;
  skill_stats?: ReportPoolSkillStats[];
}
export interface ManagedBatchEvent {
  event_id: string;
  event_type: string;
  execution_id: string | null;
  member_id: string | null;
  actor_id: string;
  occurred_at: string;
  details: Record<string, unknown>;
}
export interface ManagedSkippedMember {
  tenant_id: string;
  agent_id: string;
  job_id: string;
  job_name: string | null;
  member_role: "parent" | "child";
  reason: string;
}
export interface ManagedDependencyCheck {
  check_id: number;
  dependency_id: string;
  checked_at: string | null;
  ready: boolean;
  http_status: number | null;
  latency_ms: number | null;
  reason: string | null;
  response_digest: string;
}

export interface ManagedDependencyChecks {
  items: ManagedDependencyCheck[];
  total: number;
  page: number;
  page_size: number;
}

export interface ManagedBatchList {
  items: ManagedBatch[];
  total: number;
  page: number;
  page_size: number;
  stats: {
    total_batches: number;
    total_members: number;
    done_members: number;
    failed_members: number;
    running_batches: number;
  };
}
export interface ManagedBatchDetail {
  batch: ManagedBatch;
  members: ManagedBatchMember[];
  skipped_members?: ManagedSkippedMember[] | null;
  member_total: number;
  member_page: number;
  member_page_size: number;
  events: ManagedBatchEvent[];
  event_total: number;
  event_page: number;
  event_page_size: number;
}
export type ManagedFailureFilters = {
  start_time?: string;
  end_time?: string;
  status?: string;
  has_members?: boolean;
  follow_min?: number;
  follow_max?: number;
  query?: string;
};
export interface ManagedFailureSummary {
  total: number;
  queried_at: string;
  groups: {
    failure_type: string;
    label: string;
    count: number;
    details: { message: string; count: number }[];
    error_types?: { error_type: string | null; count: number }[];
  }[];
}
export interface ManagedMemberAttempt {
  execution_id: string;
  business_attempt: number;
  current: boolean;
  status: string;
  settled_status: string | null;
  settled_error_code?: string | null;
  started_at: string | null;
  finished_at: string | null;
  error_type: string | null;
  error_message: string;
}

export interface ManagedSubtask {
  task_id: string;
  status: string | null;
  started_at: string | null;
  finished_at: string | null;
  error_type: string | null;
  error_reason: string | null;
}

export interface ManagedSubtaskDetail {
  task_id: string;
  cust_nm: string | null;
  custuid: string | null;
  bbk_org_id: string | null;
  factory_trace_id: string | null;
  skill_ids: string[];
  skill_names?: string[];
}

export interface ManagedAttemptTarget {
  source: string;
  batchId: string;
  memberId: string;
  executionId: string;
}

export type ManagedSubtaskTarget =
  | ManagedAttemptTarget
  | {
      source: string;
      occupantId: string;
      attemptId: string;
    };
export interface RetryCandidate {
  member_id: string;
  execution_id: string;
  member_version: number;
  execution_version: number;
  definition_version: number;
  business_attempt: number;
}
export interface FailureMember extends RetryCandidate {
  error_type?: string | null;
  error_message?: string;
  error_code?: string | null;
  settled_error_code?: string | null;
  tenant_id: string;
  job_id: string;
  failure_type: string;
  status: string;
  transport_only: boolean;
  retryable?: boolean;
  requires_stopped_confirmation?: boolean;
  execution_definition_version: number;
}
export interface ManagedFailurePreview {
  counts: { failure_type: string; label: string; count: number }[];
  items: FailureMember[];
  matched_count: number;
  has_more: boolean;
  offset?: number;
}
export interface ManagedRetryBody {
  request_id: string;
  candidates: RetryCandidate[];
  confirm_stopped: boolean;
}
export interface ManagedRetryResult {
  queued: number;
  skipped: number;
  reused: boolean;
  results: {
    member_id: string;
    execution_id?: string;
    status: string;
    reason?: string;
    transport_only?: boolean;
  }[];
}
export interface ManagedWorkerPool {
  provider_id: string;
  model_id: string;
}
export interface WorkerCleanupTargets {
  managed: string[];
  legacy: { id: string; attempt_count: number; batch_id: string }[];
}

export interface ManagedWorkerOccupant extends ManagedWorkerPool {
  id: string;
  tenant_id: string;
  tenant_name: string | null;
  job_id: string;
  job_name: string | null;
  started_at: string | null;
  status: string;
  execution_type: string;
  subtask_attempt_id?: string | null;
}

export interface ManagedWorkerOccupancy {
  total: number;
  page: number;
  page_size: number;
  sampled_at: string;
  items: ManagedWorkerOccupant[];
}

export interface ManagedWorkerTrendPoint {
  at: string;
  total: number;
  success: number;
  failed: number;
  requests: number;
  retries: number;
}

export interface ManagedWorkerTrends {
  bucket_seconds: number;
  points: ManagedWorkerTrendPoint[];
}

type Filters = Record<string, string | number | boolean | undefined>;
const MONITOR = "/monitor/cron/managed-dispatch";
const SCHEDULER = "/scheduler/cron/managed-dispatch/batches";
const TEMP_QUEUE = "/scheduler/cron/temp-queue";
const WORKER_CLEANUP = "/scheduler/cron/managed-dispatch/workers/cleanup";
const WORKER_POLICY = "/scheduler/cron/managed-dispatch/workers/policy";
const WORKER_STRATEGIES = "/scheduler/cron/managed-dispatch/workers/strategies";
const REPORT_POOL = "/monitor/report-pool/reports";
const REPORT_POOL_VIEW = "/monitor/cron/managed-dispatch/report-pool";
const REPORT_POOL_SCHEDULER = "/scheduler/cron/report-pool";
type WorkerPolicyPool = { provider_id: string; model_id: string };
const idPath = (id: string) => encodeURIComponent(id);
const subtaskPath = (target: ManagedSubtaskTarget) =>
  "occupantId" in target
    ? `${MONITOR}/workers/occupants/${idPath(target.occupantId)}/subtasks`
    : `${MONITOR}/batches/${idPath(target.batchId)}/members/${idPath(
        target.memberId,
      )}/attempts/${idPath(target.executionId)}/subtasks`;
function call<T>(
  source: string,
  path: string,
  filters: Filters = {},
  signal?: AbortSignal,
) {
  const params = new URLSearchParams();
  for (const [name, value] of Object.entries(filters))
    if (value !== undefined && value !== "") params.set(name, String(value));
  return request<T>(`${path}?${params}`, {
    headers: { "X-Source-Id": source },
    signal,
  });
}
/** 所有权限 Header 仍由统一认证层实时产生；不从批次记录推导角色。 */
export const managedBatchBoard = {
  attemptSubtasks: (
    target: ManagedSubtaskTarget,
    page: number,
    pageSize: number,
    signal?: AbortSignal,
  ) =>
    call<{ items: ManagedSubtask[]; total: number }>(
      target.source,
      subtaskPath(target),
      {
        page,
        page_size: pageSize,
        attempt_id: "attemptId" in target ? target.attemptId : undefined,
      },
      signal,
    ),
  attemptSubtaskDetail: (
    target: ManagedSubtaskTarget,
    taskId: string,
    signal?: AbortSignal,
  ) =>
    call<ManagedSubtaskDetail>(
      target.source,
      "occupantId" in target
        ? subtaskPath(target)
        : `${subtaskPath(target)}/detail`,
      {
        task_id: taskId,
        attempt_id: "attemptId" in target ? target.attemptId : undefined,
      },
      signal,
    ),
  workerStrategies: (source: string, signal?: AbortSignal) =>
    call<{ items: WorkerStrategyRecord[]; editable: boolean }>(
      source,
      WORKER_STRATEGIES,
      {},
      signal,
    ),
  updateWorkerStrategy: (
    source: string,
    values: WorkerStrategyCreate,
    revision: string,
  ) =>
    request<WorkerStrategyRecord>(
      `${WORKER_STRATEGIES}?${new URLSearchParams({
        strategy_id: values.strategy_id,
      })}`,
      {
        method: "PUT",
        headers: { "X-Source-Id": source },
        body: JSON.stringify({ ...values, revision }),
      },
    ),
  deleteWorkerStrategy: (
    source: string,
    { strategy_id, revision }: WorkerStrategyRecord,
  ) =>
    request<void>(
      `${WORKER_STRATEGIES}?${new URLSearchParams({ strategy_id, revision })}`,
      {
        method: "DELETE",
        headers: { "X-Source-Id": source },
      },
    ),
  workerStrategy: (source: string, strategy_id: string, signal?: AbortSignal) =>
    call<WorkerStrategyDetails>(
      source,
      `${WORKER_STRATEGIES}/detail`,
      { strategy_id },
      signal,
    ),
  createWorkerStrategy: (source: string, values: WorkerStrategyCreate) =>
    request<WorkerStrategyOption>(WORKER_STRATEGIES, {
      method: "POST",
      headers: { "X-Source-Id": source },
      body: JSON.stringify(values),
    }),
  workerPolicy: (
    source: string,
    { provider_id, model_id }: WorkerPolicyPool,
    signal?: AbortSignal,
  ) =>
    call<WorkerPolicySettings>(
      source,
      WORKER_POLICY,
      { provider_id, model_id },
      signal,
    ),
  saveWorkerPolicy: (
    source: string,
    { provider_id, model_id }: WorkerPolicyPool,
    values: WorkerPolicyUpdate,
  ) =>
    request<void>(
      `${WORKER_POLICY}?${new URLSearchParams({ provider_id, model_id })}`,
      {
        method: "PUT",
        headers: { "X-Source-Id": source },
        body: JSON.stringify(values),
      },
    ),
  dependencies: (
    source: string,
    batch: string,
    page: number,
    pageSize: number,
    signal?: AbortSignal,
  ) =>
    call<ManagedDependencyChecks>(
      source,
      `${MONITOR}/batches/${idPath(batch)}/dependencies`,
      { page, page_size: pageSize },
      signal,
    ),
  memberAttempts: (
    source: string,
    batch: string,
    member: string,
    signal?: AbortSignal,
  ) =>
    call<{ items: ManagedMemberAttempt[] }>(
      source,
      `${MONITOR}/batches/${idPath(batch)}/members/${idPath(member)}/attempts`,
      {},
      signal,
    ),
  previewSkipRemaining: (source: string, batch: string) =>
    request<{ batch_id: string; skippable: number }>(
      `${SCHEDULER}/${idPath(batch)}/skip-remaining`,
      { headers: { "X-Source-Id": source } },
    ),
  skipRemaining: (source: string, batch: string, count: number) =>
    request<{ batch_id: string; skipped: number; batch_paused: boolean }>(
      `${SCHEDULER}/${idPath(batch)}/skip-remaining`,
      {
        method: "POST",
        headers: { "X-Source-Id": source },
        body: JSON.stringify({ expected_count: count }),
      },
    ),
  pause: (source: string, batch: string, paused: boolean) =>
    request<{ batch_id: string; batch_paused: boolean }>(
      `${SCHEDULER}/${idPath(batch)}/pause`,
      {
        method: "PUT",
        headers: { "X-Source-Id": source },
        body: JSON.stringify({ paused }),
      },
    ),
  follow: (
    source: string,
    batch: string,
    level: number,
    signal?: AbortSignal,
  ) =>
    request<{ batch_id: string; batch_follow_level: number }>(
      `${SCHEDULER}/${idPath(batch)}/follow`,
      {
        method: "PUT",
        headers: { "X-Source-Id": source },
        body: JSON.stringify({ level }),
        signal,
      },
    ),
  setWorkerRatio: (source: string, batch: string, ratio: number) =>
    request<{ batch_id: string; batch_worker_ratio: number }>(
      `${SCHEDULER}/${idPath(batch)}/worker-ratio`,
      {
        method: "PUT",
        headers: { "X-Source-Id": source },
        body: JSON.stringify({ ratio }),
      },
    ),
  failureSummary: (
    source: string,
    filters: ManagedFailureFilters,
    signal?: AbortSignal,
  ) =>
    call<ManagedFailureSummary>(
      source,
      `${MONITOR}/failure-summary`,
      filters,
      signal,
    ),
  batches: (source: string, filters: Filters, signal?: AbortSignal) =>
    call<ManagedBatchList>(source, `${MONITOR}/batches`, filters, signal),
  tempBatches: (source: string, filters: Filters, signal?: AbortSignal) =>
    call<ManagedBatchList>(source, `${MONITOR}/temp-queue`, filters, signal),
  tempControl: (source: string, signal?: AbortSignal) =>
    call<{ paused: boolean; generation: number }>(
      source,
      `${TEMP_QUEUE}/control`,
      {},
      signal,
    ),
  pauseTempQueue: (source: string, paused: boolean) =>
    request<{ paused: boolean; generation: number }>(`${TEMP_QUEUE}/control`, {
      method: "PUT",
      headers: { "X-Source-Id": source },
      body: JSON.stringify({ paused }),
    }),
  clearTempQueue: (source: string) =>
    request<{ clear_generation: number }>(`${TEMP_QUEUE}/clear`, {
      method: "POST",
      headers: { "X-Source-Id": source },
    }),
  cancelTemp: (source: string, batch: string) =>
    request<{ status: string }>(`${TEMP_QUEUE}/items/${idPath(batch)}/cancel`, {
      method: "POST",
      headers: { "X-Source-Id": source },
    }),
  detail: (
    source: string,
    batch: string,
    filters: Filters,
    signal?: AbortSignal,
  ) =>
    call<ManagedBatchDetail>(
      source,
      `${MONITOR}/batches/${idPath(batch)}`,
      filters,
      signal,
    ),
  workers: (source: string, filters: Filters, signal?: AbortSignal) =>
    call<CronDispatchWorkersResponse>(
      source,
      `${MONITOR}/workers`,
      filters,
      signal,
    ),
  workerOccupants: (source: string, filters: Filters, signal?: AbortSignal) =>
    call<ManagedWorkerOccupancy>(
      source,
      `${MONITOR}/workers/occupants`,
      filters,
      signal,
    ),
  previewWorkerCleanup: (source: string, pool?: ManagedWorkerPool) =>
    call<WorkerCleanupTargets>(source, WORKER_CLEANUP, { ...pool }),
  cleanupWorkers: (source: string, targets: WorkerCleanupTargets) =>
    request<{ cleared: number; skipped: number }>(WORKER_CLEANUP, {
      method: "POST",
      headers: { "X-Source-Id": source },
      body: JSON.stringify(targets),
    }),
  workerTrends: (source: string, filters: Filters, signal?: AbortSignal) =>
    call<ManagedWorkerTrends>(
      source,
      `${MONITOR}/workers/trends`,
      filters,
      signal,
    ),
  failures: async (
    source: string,
    batch: string,
    types: string[],
    signal?: AbortSignal,
    offset = 0,
  ) => {
    const params = new URLSearchParams();
    types.forEach((type) => params.append("types", type));
    if (offset > 0) params.set("offset", String(offset));
    const result = await request<ManagedFailurePreview>(
      `${SCHEDULER}/${idPath(batch)}/failures?${params}`,
      { headers: { "X-Source-Id": source }, signal },
    );
    if (offset > 0 && result.offset !== offset)
      throw new Error("接口未返回请求的失败成员范围，请刷新后重试。");
    return result;
  },
  retry: (source: string, batch: string, body: ManagedRetryBody) =>
    request<ManagedRetryResult>(`${SCHEDULER}/${idPath(batch)}/retry`, {
      method: "POST",
      headers: { "X-Source-Id": source },
      body: JSON.stringify(body),
    }),
  reportPoolReports: (
    source: string,
    filters: {
      sapId: string;
      traceId: string;
      jobId: string;
      custUid?: string;
      skillId?: string;
      status?: ReportPoolReportFilterStatus;
      sortBy?: ReportPoolSortField;
      sortOrder?: ReportPoolSortOrder;
      page?: number;
      pageSize?: number;
    },
    signal?: AbortSignal,
  ) =>
    call<ReportPoolReportsResponse>(
      source,
      REPORT_POOL,
      { ...filters },
      signal,
    ),
  reportPoolSkillReports: (
    source: string,
    filters: {
      skillId: string;
      startTime?: string;
      endTime?: string;
      custUid?: string;
      status?: ReportPoolReportFilterStatus;
      sortBy?: ReportPoolSortField;
      sortOrder?: ReportPoolSortOrder;
      page?: number;
      pageSize?: number;
    },
    signal?: AbortSignal,
  ) =>
    call<ReportPoolReportsResponse>(
      source,
      "/monitor/report-pool/skill-reports",
      { ...filters },
      signal,
    ),
  reportPoolJobReports: (
    source: string,
    filters: {
      mainJobId: string;
      startTime?: string;
      endTime?: string;
      custUid?: string;
      status?: ReportPoolReportFilterStatus;
      sortBy?: ReportPoolSortField;
      sortOrder?: ReportPoolSortOrder;
      page?: number;
      pageSize?: number;
    },
    signal?: AbortSignal,
  ) =>
    call<ReportPoolReportsResponse>(
      source,
      "/monitor/report-pool/job-reports",
      { ...filters },
      signal,
    ),
  reportPoolReportHistory: (
    source: string,
    filters: {
      sapId: string;
      traceId: string;
      jobId: string;
      custUid: string;
      skillId: string;
      attemptIndex?: number;
    },
    signal?: AbortSignal,
  ) =>
    call<ReportPoolReportHistoryResponse>(
      source,
      `${REPORT_POOL}/history`,
      { ...filters },
      signal,
    ),
  reportPoolSkillStats: (
    source: string,
    filters: { start_time?: string; end_time?: string } = {},
    signal?: AbortSignal,
  ) =>
    call<ReportPoolSkillStatsResponse>(
      source,
      `${REPORT_POOL_VIEW}/skill-stats`,
      { ...filters },
      signal,
    ),
  reportPoolJobStats: (
    source: string,
    filters: { start_time?: string; end_time?: string } = {},
    signal?: AbortSignal,
  ) =>
    call<ReportPoolJobStatsResponse>(
      source,
      `${REPORT_POOL_VIEW}/job-stats`,
      { ...filters },
      signal,
    ),
  reportPoolOccupants: (
    source: string,
    filters: { skillId?: string; page?: number; page_size?: number } = {},
    signal?: AbortSignal,
  ) =>
    call<ReportPoolOccupantsResponse>(
      source,
      `${REPORT_POOL_VIEW}/occupants`,
      { ...filters },
      signal,
    ),
  reportPoolCapacity: (
    source: string,
    filters: {
      start_time?: string;
      end_time?: string;
      page?: number;
      page_size?: number;
    } = {},
    signal?: AbortSignal,
  ) =>
    call<ReportPoolCapacityResponse>(
      source,
      `${REPORT_POOL_VIEW}/capacity`,
      { ...filters },
      signal,
    ),
  reportPoolWorkerHistory: (
    source: string,
    filters: Filters,
    signal?: AbortSignal,
  ) =>
    call<
      Pick<
        CronDispatchWorkersResponse,
        "source_id" | "capacity_events" | "capacity_events_next_cursor"
      >
    >(source, `${MONITOR}/report-pool/workers/history`, filters, signal),
  reportPoolSkillTasks: (
    source: string,
    skillId: string,
    page: number,
    range: { start_time: string; end_time: string },
    signal?: AbortSignal,
    pageSize = 20,
  ) =>
    call<{ items: ReportPoolSkillTask[]; total: number }>(
      source,
      `${MONITOR}/report-pool/skill-tasks`,
      { skillId, page, page_size: pageSize, ...range },
      signal,
    ),
  skipReportPoolSkillTasks: (
    source: string,
    skillId: string,
    range: { start_time: string; end_time: string },
  ) =>
    request<{ skipped: number }>(
      `/scheduler/cron/report-pool/skill-tasks/skip?${new URLSearchParams({
        skillId,
        ...range,
      })}`,
      { method: "POST", headers: { "X-Source-Id": source } },
    ),
  reportPoolWorkers: (
    source: string,
    filters: {
      page?: number;
      page_size?: number;
      capacity_page?: number;
      capacity_page_size?: number;
      skillId?: string;
      start_time?: string;
      end_time?: string;
    },
    signal?: AbortSignal,
  ) =>
    call<ReportPoolWorkersResponse>(
      source,
      "/monitor/cron/managed-dispatch/report-pool/workers",
      filters,
      signal,
    ),
  reportPoolStatuses: (
    source: string,
    items: ReportPoolStatusTarget[],
    signal?: AbortSignal,
  ) =>
    request<ReportPoolStatusesResponse>(
      "/monitor/report-pool/member-statuses",
      {
        method: "POST",
        headers: { "X-Source-Id": source },
        body: JSON.stringify({ items }),
        signal,
      },
    ),
  reportPoolPauseStatus: (
    source: string,
    skillId?: string,
    signal?: AbortSignal,
  ) =>
    call<ReportPoolPauseStatus>(
      source,
      `${REPORT_POOL_VIEW}/pause-status`,
      { skillId },
      signal,
    ),
  setReportPoolPaused: (
    source: string,
    body: { sourceId: string; paused: boolean; skillId?: string },
  ) =>
    request<ReportPoolPauseStatus>(`${REPORT_POOL_SCHEDULER}/pause`, {
      method: "POST",
      headers: { "X-Source-Id": source },
      body: JSON.stringify(body),
    }),
  retryReportPool: (
    source: string,
    body: {
      sourceId: string;
      sapId: string;
      traceId: string;
      jobId: string;
      custUid: string;
      skillId: string;
      confirmedReportTaskId?: number;
      expectedReportTaskId?: number;
    },
  ) =>
    request<ReportPoolRetryResponse>("/scheduler/cron/report-pool/retry", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  retryReportPoolBatch: (source: string, body: ReportPoolBatchRetryRequest) =>
    request<ReportPoolRetryResponse>(
      "/scheduler/cron/report-pool/retry-batch",
      {
        method: "POST",
        body: JSON.stringify(body),
      },
    ),
  rerunReportPool: (
    source: string,
    body: {
      sourceId: string;
      sapId: string;
      traceId: string;
      jobId: string;
      custUid: string;
      skillId: string;
      expectedReportTaskId?: number;
    },
  ) =>
    request<ReportPoolRetryResponse>(`${REPORT_POOL_SCHEDULER}/rerun`, {
      method: "POST",
      headers: { "X-Source-Id": source },
      body: JSON.stringify(body),
    }),
  rerunReportPoolBatch: (source: string, body: ReportPoolBatchScope) =>
    request<ReportPoolRetryResponse>(`${REPORT_POOL_SCHEDULER}/rerun-batch`, {
      method: "POST",
      headers: { "X-Source-Id": source },
      body: JSON.stringify(body),
    }),
  skipReportPoolTask: (
    source: string,
    body: { sourceId: string; reportTaskId: number },
  ) =>
    request<ReportPoolSkipResponse>(`${REPORT_POOL_SCHEDULER}/tasks/skip`, {
      method: "POST",
      headers: { "X-Source-Id": source },
      body: JSON.stringify(body),
    }),
  cancelUnfinishedReportPool: (
    source: string,
    body: ReportPoolBatchScope | ReportPoolSourceBatchScope,
  ) =>
    request<ReportPoolCancelResponse>(
      `${REPORT_POOL_SCHEDULER}/cancel-unfinished`,
      {
        method: "POST",
        headers: { "X-Source-Id": source },
        body: JSON.stringify(body),
      },
    ),
  retryFailedReportPoolBatch: (
    source: string,
    body: ReportPoolBatchScope | ReportPoolSourceBatchScope,
  ) =>
    request<ReportPoolRetryResponse>(
      `${REPORT_POOL_SCHEDULER}/retry-failed-batch`,
      {
        method: "POST",
        headers: { "X-Source-Id": source },
        body: JSON.stringify(body),
      },
    ),
};

export function retryCandidates(items: FailureMember[]): RetryCandidate[] {
  return items.map(
    ({
      member_id,
      execution_id,
      member_version,
      execution_version,
      definition_version,
      business_attempt,
    }) => ({
      member_id,
      execution_id,
      member_version,
      execution_version,
      definition_version,
      business_attempt,
    }),
  );
}
