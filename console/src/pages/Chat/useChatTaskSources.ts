import { useCallback, useEffect, useMemo, useSyncExternalStore } from "react";
import type { Dispatch, SetStateAction } from "react";
import type { CronJobSpecOutput } from "@/api/types";
import {
  chatTaskSourceStore,
  type TaskOwner,
  type TaskRefreshReason,
} from "@/stores/chatTaskSourceStore";
import { currentCronContext, cronAccessKey } from "@/api/cronTaskContext";
import { useAgentStore } from "@/stores/agentStore";
import { useIframeStore } from "@/stores/iframeStore";

/** Subscribers share one identity-scoped read lifecycle and complete-source facts. */
export function useChatTaskSources(chatId?: string) {
  const identity = useIframeStore((state) =>
    JSON.stringify([
      state.userId,
      state.source,
      state.manager,
      state.isSuperManager,
    ]),
  );
  const agent = useAgentStore((state) => state.selectedAgent);
  const context = useMemo(currentCronContext, [identity, agent]);
  const scopeKey = cronAccessKey(context);
  const snapshot = useSyncExternalStore(
    chatTaskSourceStore.subscribe,
    chatTaskSourceStore.getSnapshot,
  );
  const current = snapshot.key === scopeKey;
  const epoch = snapshot.epoch;
  useEffect(() => {
    chatTaskSourceStore.activate(context, scopeKey);
  }, [context, scopeKey]);
  useEffect(
    () => (current ? chatTaskSourceStore.retain(context, scopeKey) : undefined),
    [context, scopeKey, current],
  );
  useEffect(
    () =>
      current
        ? chatTaskSourceStore.retainOpenChat(chatId, scopeKey, epoch)
        : undefined,
    [chatId, scopeKey, epoch, current],
  );
  const refreshJobs = useCallback(
    async (options?: { owner?: TaskOwner; reason?: TaskRefreshReason }) => {
      if (
        chatTaskSourceStore.getSnapshot().key !== scopeKey ||
        chatTaskSourceStore.getSnapshot().epoch !== epoch
      )
        return;
      await chatTaskSourceStore.refresh(options?.owner, options?.reason);
    },
    [scopeKey, epoch],
  );
  const setJobs: Dispatch<SetStateAction<CronJobSpecOutput[]>> = useCallback(
    (update) => {
      chatTaskSourceStore.setJobs(
        (jobs) => (typeof update === "function" ? update(jobs) : update),
        scopeKey,
        epoch,
      );
    },
    [scopeKey, epoch],
  );
  const beginTaskMutation = useCallback(
    (owner: TaskOwner) =>
      chatTaskSourceStore.beginMutation(owner, scopeKey, epoch),
    [scopeKey, epoch],
  );
  const jobs = current ? snapshot.scheduler.optimistic ?? snapshot.scheduler.items : [];
  const presence = useMemo(
    () => ({
      legacy: null,
      scheduler: current ? snapshot.scheduler.membership : null,
    }),
    [current, snapshot.scheduler.membership],
  );
  const error = current ? snapshot.scheduler.error : null;
  const loaded =
    current &&
    !snapshot.scheduler.loading &&
    (snapshot.scheduler.membership !== null || snapshot.scheduler.error !== null);
  return {
    jobs,
    error,
    loaded,
    presence,
    epoch,
    active: current,
    setJobs,
    refreshJobs,
    beginTaskMutation,
    context,
    scopeKey,
  };
}
