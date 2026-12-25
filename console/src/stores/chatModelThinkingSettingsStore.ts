import { create } from "zustand";
import { chatApi } from "../api/modules/chat";
import type { ChatModelThinkingSettings } from "../api/types";

export interface ChatThinkingSettingsEntryState {
  settings: ChatModelThinkingSettings;
  saved: boolean;
}

interface ChatModelThinkingSettingsState {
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

function nextVersion(key: string): number {
  const version = (versions.get(key) ?? 0) + 1;
  versions.set(key, version);
  return version;
}

function initialCollections() {
  return { entries: {}, loaded: {}, loading: {} };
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
          if (versions.get(key) === version) {
            set((current) => ({
              entries: { ...current.entries, [key]: entry },
              loaded: { ...current.loaded, [key]: true },
              loading: { ...current.loading, [key]: false },
            }));
          }
          return entry;
        })
        .catch((error: unknown) => {
          if (versions.get(key) === version) {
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

    setSettings(chatId, providerId, model, settings, saved = true) {
      if (!chatId) return;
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
      versions.clear();
      inflight.clear();
      set(initialCollections());
    },
  }));

export { thinkingKey as chatThinkingSettingsKey };
