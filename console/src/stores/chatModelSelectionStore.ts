import { create } from "zustand";
import { chatApi } from "../api/modules/chat";
import type { ChatModelSelection } from "../api/types";

interface ChatModelSelectionState {
  selections: Record<string, ChatModelSelection | null>;
  loaded: Record<string, boolean>;
  loading: Record<string, boolean>;
  loadSelection: (
    chatId: string,
    options?: { force?: boolean },
  ) => Promise<ChatModelSelection | null>;
  setSelection: (chatId: string, selection: ChatModelSelection | null) => void;
  reset: () => void;
}

const inflight = new Map<string, Promise<ChatModelSelection | null>>();
const versions = new Map<string, number>();

function nextVersion(chatId: string): number {
  const version = (versions.get(chatId) ?? 0) + 1;
  versions.set(chatId, version);
  return version;
}

function initialCollections() {
  return { selections: {}, loaded: {}, loading: {} };
}

export const useChatModelSelectionStore = create<ChatModelSelectionState>(
  (set, get) => ({
    ...initialCollections(),

    loadSelection(chatId, options) {
      if (!chatId) return Promise.resolve(null);
      const force = options?.force === true;
      const state = get();
      if (!force && state.loaded[chatId]) {
        return Promise.resolve(state.selections[chatId] ?? null);
      }
      if (!force) {
        const pending = inflight.get(chatId);
        if (pending) return pending;
      }
      const version = nextVersion(chatId);
      set((current) => ({
        loading: { ...current.loading, [chatId]: true },
      }));
      const promise = chatApi
        .getChatModelSelection(chatId)
        .then((view) => {
          const selection = view.model_selection ?? null;
          if (versions.get(chatId) === version) {
            set((current) => ({
              selections: {
                ...current.selections,
                [chatId]: selection,
              },
              loaded: { ...current.loaded, [chatId]: true },
              loading: { ...current.loading, [chatId]: false },
            }));
          }
          return selection;
        })
        .catch((error: unknown) => {
          const status = (error as { status?: number } | null)?.status;
          if (versions.get(chatId) === version) {
            if (status === 404) {
              set((current) => ({
                selections: { ...current.selections, [chatId]: null },
                loaded: { ...current.loaded, [chatId]: false },
                loading: { ...current.loading, [chatId]: false },
              }));
              return null;
            }
            set((current) => ({
              loaded: { ...current.loaded, [chatId]: false },
              loading: { ...current.loading, [chatId]: false },
            }));
          }
          throw error;
        })
        .finally(() => {
          if (inflight.get(chatId) === promise) {
            inflight.delete(chatId);
          }
        });
      inflight.set(chatId, promise);
      return promise;
    },

    setSelection(chatId, selection) {
      if (!chatId) return;
      nextVersion(chatId);
      set((current) => ({
        selections: { ...current.selections, [chatId]: selection },
        loaded: { ...current.loaded, [chatId]: true },
        loading: { ...current.loading, [chatId]: false },
      }));
    },

    reset() {
      versions.clear();
      inflight.clear();
      set(initialCollections());
    },
  }),
);
