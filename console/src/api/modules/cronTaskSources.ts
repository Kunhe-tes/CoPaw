import { request } from "../request";
import { cronAccessKey, cronContextHeaders } from "../cronTaskContext";
import type { CronJobSpecOutput } from "../types/cronjob";
import type {
  ManagedCronContext,
  ManagedJob,
  ManagedJobDetail,
} from "../types/schedulerCron";
import type {
  CronTaskOrigin,
  SourcedCronTask,
  SourcedManagedTask,
} from "../types/cronTaskSource";
import { schedulerCronApi } from "./schedulerCron";

export function taskOrigin(task: CronJobSpecOutput): CronTaskOrigin | null {
  return (task as Partial<SourcedCronTask>).clientTaskOrigin ?? null;
}

export function isSchedulerTask(
  task: CronJobSpecOutput,
): task is SourcedManagedTask {
  return taskOrigin(task)?.owner === "scheduler";
}

export function tagTask(
  task: CronJobSpecOutput,
  owner: CronTaskOrigin["owner"],
  context: ManagedCronContext,
  accessKey = cronAccessKey(context),
): SourcedCronTask {
  return {
    ...task,
    clientTaskOrigin: { owner, context: { ...context }, accessKey },
  };
}

export function taskIdentityKey(task: CronJobSpecOutput): string {
  const origin = taskOrigin(task);
  if (!origin) return task.id;
  return JSON.stringify([
    origin.owner,
    origin.context.tenant_id,
    origin.context.source_id,
    origin.context.agent_id,
    task.id,
  ]);
}

export function sameTask(
  left: CronJobSpecOutput,
  right: CronJobSpecOutput,
): boolean {
  return taskIdentityKey(left) === taskIdentityKey(right);
}

function managedTask(
  job: ManagedJob,
  context: ManagedCronContext,
  accessKey: string,
): SourcedManagedTask {
  if (
    job.management_owner !== "scheduler" ||
    !Number.isInteger(job.definition_version) ||
    job.definition_version < 1 ||
    job.tenant_id !== context.tenant_id ||
    job.source_id !== context.source_id ||
    job.agent_id !== context.agent_id
  )
    throw new Error("invalid_managed_task_identity");
  return tagTask(job, "scheduler", context, accessKey) as SourcedManagedTask;
}

export async function loadTaskSource(
  owner: CronTaskOrigin["owner"],
  context: ManagedCronContext,
  signal?: AbortSignal,
  accessKey = cronAccessKey(context),
): Promise<SourcedCronTask[]> {
  if (owner === "legacy") return [];
  const jobs = await schedulerCronApi.listAll(context, { signal });
  return jobs.map((job) => managedTask(job, context, accessKey));
}

async function optionalDetail<T>(
  context: ManagedCronContext,
  path: string,
): Promise<T | null> {
  try {
    return await request<T>(path, { headers: cronContextHeaders(context) });
  } catch (error) {
    if (
      error &&
      typeof error === "object" &&
      "status" in error &&
      error.status === 404
    )
      return null;
    throw error;
  }
}

/** Confirm the task in the active Scheduler workspace before writing. */
export async function resolveTaskOrigin(
  context: ManagedCronContext,
  id: string,
): Promise<CronTaskOrigin> {
  const accessKey = cronAccessKey(context);
  const detail = await optionalDetail<ManagedJobDetail>(
    context,
    `/scheduler/cron/jobs/${encodeURIComponent(id)}`,
  );
  if (
    !detail ||
    detail.management_owner !== "scheduler" ||
    detail.spec.id !== id ||
    detail.spec.tenant_id !== context.tenant_id ||
    detail.spec.source_id !== context.source_id ||
    detail.agent_id !== context.agent_id
  )
    throw new Error("无法确认报告任务完整身份，未标记已读");
  return { owner: "scheduler", context: { ...context }, accessKey };
}
