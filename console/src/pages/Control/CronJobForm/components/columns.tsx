import type { CronJobSpecOutput } from "../../../../api/types";

type CronJob = CronJobSpecOutput;

export interface BroadcastParentInfo {
  sourceJobId: string;
  sourceJobName: string;
  sourceTenantId: string;
  sourceTenantName: string;
  sourceBbkId: string;
}

function optionalMetaText(value: unknown): string {
  if (typeof value === "string") {
    return value.trim();
  }
  if (value === null || value === undefined) {
    return "";
  }
  return String(value).trim();
}

export function getBroadcastParentInfo(job: CronJob): BroadcastParentInfo {
  const meta = job.meta || {};
  return {
    sourceJobId: optionalMetaText(meta.broadcast_source_job_id),
    sourceJobName: optionalMetaText(meta.broadcast_source_job_name),
    sourceTenantId: optionalMetaText(meta.broadcast_source_tenant_id),
    sourceTenantName: optionalMetaText(meta.broadcast_source_tenant_name),
    sourceBbkId: optionalMetaText(meta.broadcast_source_bbk_id),
  };
}

export function isBroadcastChildJob(job: CronJob): boolean {
  return Boolean(getBroadcastParentInfo(job).sourceJobId);
}
