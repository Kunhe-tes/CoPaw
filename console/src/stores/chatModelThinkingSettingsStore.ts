import { create } from "zustand";
import { chatApi } from "../api/modules/chat";
import { useIframeStore } from "./iframeStore";
import type { ChatModelThinkingSettings } from "../api/types";

export interface ChatThinkingSettingsEntryState {
  settings: ChatModelThinkingSettings;
  saved: boolean;
}

interface ChatModelThinkingSettingsState {
  scopeVersion: number;
  entries: Record<string, ChatThinkingSettingsEntryState>;
  loaded: Record<string, boolean>;
  loading: Record<string, boolean>;
  loadSettings: (
    chatId: string,
    providerId: string,
    model: string,
    options?: { force?: boolean },
  ) => Promise<ChatThinkingSettingsEntryState>;
  setSettings: (
    chatId: string,
    providerId: string,
    model: string,
    settings: ChatModelThinkingSettings,
    saved?: boolean,
    expectedScopeVersion?: number,
  ) => void;
  reset: () => void;
}

function thinkingKey(
  chatId: string,
  providerId: string,
  model: string,
): string {
  return `${chatId}\u0000${providerId}\u0000${model}`;
}

const inflight = new Map<string, Promise<ChatThinkingSettingsEntryState>>();
const versions = new Map<string, number>();
let generation = 0;

function nextVersion(key: string): number {
  const version = (versions.get(key) ?? 0) + 1;
  versions.set(key, version);
  return version;
}

function initialCollections() {
  return { scopeVersion: generation, entries: {}, loaded: {}, loading: {} };
}

export const useChatModelThinkingSettingsStore =
  create<ChatModelThinkingSettingsState>((set, get) => ({
    ...initialCollections(),

    loadSettings(chatId, providerId, model, options) {
      if (!chatId) {
        return Promise.resolve({
          settings: { enable_thinking: null, reasoning_effort: null },
          saved: false,
        });
      }
      const key = thinkingKey(chatId, providerId, model);
      const force = options?.force === true;
      const state = get();
      if (!force && state.loaded[key] && state.entries[key]) {
        return Promise.resolve(state.entries[key]);
      }
      if (!force) {
        const pending = inflight.get(key);
        if (pending) return pending;
      }
      const version = nextVersion(key);
      const requestGeneration = generation;
      set((current) => ({
        loading: { ...current.loading, [key]: true },
      }));
      const promise = chatApi
        .getChatModelThinkingSettings(chatId, providerId, model)
        .then((view) => {
          const entry: ChatThinkingSettingsEntryState = {
            settings: view.settings,
            saved: Boolean(view.saved),
          };
          if (
            generation === requestGeneration &&
            versions.get(key) === version
          ) {
            set((current) => ({
              entries: { ...current.entries, [key]: entry },
              loaded: { ...current.loaded, [key]: true },
              loading: { ...current.loading, [key]: false },
            }));
          }
          return entry;
        })
        .catch((error: unknown) => {
          if (
            generation === requestGeneration &&
            versions.get(key) === version
          ) {
            set((current) => ({
              loaded: { ...current.loaded, [key]: false },
              loading: { ...current.loading, [key]: false },
            }));
          }
          throw error;
        })
        .finally(() => {
          if (inflight.get(key) === promise) {
            inflight.delete(key);
          }
        });
      inflight.set(key, promise);
      return promise;
    },

    setSettings(
      chatId,
      providerId,
      model,
      settings,
      saved = true,
      expectedScopeVersion,
    ) {
      if (!chatId) return;
      if (
        expectedScopeVersion !== undefined &&
        expectedScopeVersion !== generation
      ) {
        return;
      }
      const key = thinkingKey(chatId, providerId, model);
      nextVersion(key);
      set((current) => ({
        entries: {
          ...current.entries,
          [key]: {
            settings: { ...settings },
            saved,
          },
        },
        loaded: { ...current.loaded, [key]: true },
        loading: { ...current.loading, [key]: false },
      }));
    },

    reset() {
      generation += 1;
      versions.clear();
      inflight.clear();
      set(initialCollections());
    },
  }));

const resetForIdentityChange = () =>
  useChatModelThinkingSettingsStore.getState().reset();

if (typeof window !== "undefined") {
  window.addEventListener("swe:auth-cleared", resetForIdentityChange);
  window.addEventListener("swe:auth-ready", resetForIdentityChange);
  window.addEventListener("swe:current-user-id-change", resetForIdentityChange);
}

useIframeStore.subscribe((current, previous) => {
  const currentScope = [
    current.userId,
    current.source,
    current.bbk,
    current.space,
    current.sysId,
    current.token,
    current.authHeaders,
  ];
  const previousScope = [
    previous.userId,
    previous.source,
    previous.bbk,
    previous.space,
    previous.sysId,
    previous.token,
    previous.authHeaders,
  ];
  if (JSON.stringify(currentScope) !== JSON.stringify(previousScope)) {
    resetForIdentityChange();
  }
});

export { thinkingKey as chatThinkingSettingsKey };
