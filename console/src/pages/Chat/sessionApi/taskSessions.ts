interface SessionLike {
  id?: string;
  meta?: Record<string, unknown> | null;
}

export function filterStaleTaskSessions<T extends SessionLike>(
  sessions: T[],
  activeTaskJobIds: ReadonlySet<string> | TaskPresence | null,
): T[] {
  if (activeTaskJobIds === null) {
    return [...sessions];
  }

  return sessions.filter((session) => {
    const meta = session.meta ?? {};
    if (meta.session_kind !== "task") {
      return true;
    }

    const taskJobId = String(meta.task_job_id ?? "").trim();
    if (!taskJobId) return false;
    if ("has" in activeTaskJobIds) return activeTaskJobIds.has(taskJobId);
    const owner = meta.management_owner;
    if (owner === "scheduler")
      return (
        activeTaskJobIds.scheduler === null ||
        activeTaskJobIds.scheduler.has(taskJobId)
      );
    // Old task sessions remain accessible as history after retirement.
    return true;
  });
}
import type { TaskPresence } from "@/api/types/cronTaskSource";
