import {
  useEffect,
  useLayoutEffect,
  useCallback,
  useRef,
  useMemo,
  useState,
} from "react";
import { Button, Dropdown, Spin, Switch, Tooltip } from "antd";
import { useAppMessage } from "../../../hooks/useAppMessage";
import { CheckOutlined, LoadingOutlined } from "@ant-design/icons";
import { SparkDownLine } from "@agentscope-ai/icons";
import { useLocation } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { chatApi } from "../../../api/modules/chat";
import { useProviderModelStore } from "../../../stores/providerModelStore";
import { useChatModelSelectionStore } from "../../../stores/chatModelSelectionStore";
import {
  chatThinkingSettingsKey,
  useChatModelThinkingSettingsStore,
} from "../../../stores/chatModelThinkingSettingsStore";
import { getModelIcon } from "./modelIcon";
import type {
  ChatModelSelection,
  ChatModelThinkingSettings,
  ModelRuntimeConfig,
  ProviderInfo,
  ReasoningEffort,
} from "../../../api/types";
import styles from "./index.module.less";

interface EligibleModel {
  providerId: string;
  providerName: string;
  model: ProviderInfo["models"][number];
}

interface ModelSelectorProps {
  chatId?: string | null;
  /**
   * Keep the same object reference across renders of a draft.
   * Pass a new reference when switching to a different draft.
   */
  draftIdentity?: object;
  onEnsureChatId?: (
    onResolved: (chatId: string) => void,
  ) => Promise<string | null>;
}

type SaveScope = {
  selectionVersion: number;
  thinkingVersion: number;
};

type ModelChange =
  | { kind: "selection"; selection: ChatModelSelection }
  | {
      kind: "thinking";
      providerId: string;
      modelId: string;
      settings: ChatModelThinkingSettings;
      updates: Partial<ChatModelThinkingSettings>;
    };

type SaveOperation = { scope: SaveScope; change: ModelChange };
type OperationKey = string | object;

const DEFAULT_DRAFT_IDENTITY = {};

const REASONING_EFFORT_LABELS: Record<ReasoningEffort, string> = {
  low: "低",
  medium: "中",
  high: "高",
  max: "极高",
};

const REASONING_EFFORT_HINTS: Record<ReasoningEffort, string> = {
  low: "更快响应",
  medium: "平衡速度与推理",
  high: "平衡推理效果与速度",
  max: "优先推理质量",
};

const REASONING_EFFORT_LABEL_KEYS: Record<ReasoningEffort, string> = {
  low: "modelSelector.reasoningLow",
  medium: "modelSelector.reasoningMedium",
  high: "modelSelector.reasoningHigh",
  max: "modelSelector.reasoningMax",
};

const REASONING_EFFORT_HINT_KEYS: Record<ReasoningEffort, string> = {
  low: "modelSelector.reasoningLowHint",
  medium: "modelSelector.reasoningMediumHint",
  high: "modelSelector.reasoningHighHint",
  max: "modelSelector.reasoningMaxHint",
};

export default function ModelSelector({
  chatId: chatIdProp,
  draftIdentity = DEFAULT_DRAFT_IDENTITY,
  onEnsureChatId,
}: ModelSelectorProps) {
  const { t } = useTranslation();
  const location = useLocation();
  const routeChatId = location.pathname.match(/^\/chat\/(.+)$/)?.[1] ?? null;
  const chatId = chatIdProp === undefined ? routeChatId : chatIdProp;
  const providers = useProviderModelStore((state) => state.providers);
  const activeModels = useProviderModelStore((state) => state.activeModels);
  const loading = useProviderModelStore((state) => state.loading);
  const loadModelData = useProviderModelStore((state) => state.loadModelData);
  const selectionScopeVersion = useChatModelSelectionStore(
    (state) => state.scopeVersion,
  );
  const thinkingScopeVersion = useChatModelThinkingSettingsStore(
    (state) => state.scopeVersion,
  );
  const scope = useMemo<SaveScope>(
    () => ({
      selectionVersion: selectionScopeVersion,
      thinkingVersion: thinkingScopeVersion,
    }),
    [selectionScopeVersion, thinkingScopeVersion],
  );
  const loadSelection = useChatModelSelectionStore(
    (state) => state.loadSelection,
  );
  const setSelection = useChatModelSelectionStore(
    (state) => state.setSelection,
  );
  const [operations, setOperations] = useState(
    () => new Map<OperationKey, SaveOperation>(),
  );
  const operationsRef = useRef(operations);
  const [draft, setDraft] = useState<{
    identity: object;
    chatId: string;
    scope: SaveScope;
  }>();
  const currentDraft =
    draft?.identity === draftIdentity && draft.scope === scope
      ? draft
      : undefined;
  const [open, setOpen] = useState(false);
  const resolvedChatId = chatId ?? currentDraft?.chatId ?? null;
  const visibleKey = resolvedChatId ?? draftIdentity;
  const explicitSelection = useChatModelSelectionStore((state) =>
    resolvedChatId ? state.selections[resolvedChatId] ?? null : null,
  );
  const operation = operations.get(visibleKey);
  const pendingChange = operation?.scope === scope ? operation.change : null;
  const saving = pendingChange !== null;
  const { message } = useAppMessage();

  const visibleKeyRef = useRef<OperationKey>();
  useLayoutEffect(() => {
    visibleKeyRef.current = visibleKey;
    return () => {
      visibleKeyRef.current = undefined;
    };
  }, [visibleKey]);

  const fetchData = useCallback(async () => {
    try {
      // Use tenant-level scope (agent scope deprecated)
      await loadModelData({ scope: "effective" });
    } catch (err) {
      console.error("ModelSelector: failed to load data", err);
    }
    if (
      !resolvedChatId ||
      selectionScopeVersion !==
        useChatModelSelectionStore.getState().scopeVersion
    ) {
      return;
    }
    try {
      await loadSelection(resolvedChatId);
    } catch (err) {
      console.error("ModelSelector: failed to load chat model", err);
    }
  }, [resolvedChatId, loadModelData, loadSelection, selectionScopeVersion]);

  useEffect(() => {
    fetchData();
  }, [fetchData]);

  useEffect(() => {
    if (draft && (chatId || !currentDraft)) setDraft(undefined);
  }, [chatId, draft, currentDraft]);

  useEffect(() => {
    const current = operationsRef.current;
    const scoped = new Map(
      [...current].filter(([, entry]) => entry.scope === scope),
    );
    if (scoped.size !== current.size) {
      operationsRef.current = scoped;
      setOperations(scoped);
    }
  }, [scope]);

  // Re-sync active model whenever the route switches back to /chat
  const prevPathRef = useRef(location.pathname);
  useEffect(() => {
    const prev = prevPathRef.current;
    const curr = location.pathname;
    prevPathRef.current = curr;
    const comingToChat = curr.startsWith("/chat") && !prev.startsWith("/chat");
    if (comingToChat) {
      // Use tenant-level scope (agent scope deprecated)
      loadModelData({ scope: "effective" }).catch(() => {});
      if (resolvedChatId)
        loadSelection(resolvedChatId, { force: true }).catch(() => {});
    }
  }, [resolvedChatId, loadModelData, loadSelection, location.pathname]);

  const eligibleModels: EligibleModel[] = useMemo(
    () =>
      providers
        .filter((p) => {
          const hasModels =
            (p.models?.length ?? 0) + (p.extra_models?.length ?? 0) > 0;
          if (!hasModels) return false;
          if (p.require_api_key === false) return !!p.base_url;
          if (p.is_custom) return !!p.base_url;
          if (p.require_api_key ?? true) return !!p.api_key;
          return true;
        })
        .flatMap((provider) =>
          [...(provider.models ?? []), ...(provider.extra_models ?? [])].map(
            (model) => ({
              providerId: provider.id,
              providerName: provider.name,
              model,
            }),
          ),
        ),
    [providers],
  );

  const activeProviderId = activeModels?.active_llm?.provider_id;
  const activeModelId = activeModels?.active_llm?.model;
  const selectedSelection =
    pendingChange?.kind === "selection"
      ? pendingChange.selection
      : explicitSelection;
  const selectedProviderId = selectedSelection?.provider_id ?? activeProviderId;
  const selectedModelId = selectedSelection?.model ?? activeModelId;

  const runtimeConfig: ModelRuntimeConfig | null = useMemo(() => {
    const provider = providers.find((item) => item.id === selectedProviderId);
    return provider?.model_configs?.[selectedModelId || ""] ?? null;
  }, [providers, selectedProviderId, selectedModelId]);

  const defaultThinkingSettings = useMemo<ChatModelThinkingSettings>(() => {
    if (!runtimeConfig) {
      return { enable_thinking: null, reasoning_effort: null };
    }
    const supported = runtimeConfig.supported_reasoning_efforts ?? [];
    const rawEffort =
      runtimeConfig.default_reasoning_effort ??
      runtimeConfig.reasoning_effort ??
      null;
    return {
      enable_thinking:
        runtimeConfig.default_enable_thinking === undefined
          ? runtimeConfig.supports_enable_thinking
            ? runtimeConfig.enable_thinking
            : null
          : runtimeConfig.default_enable_thinking,
      reasoning_effort:
        rawEffort !== null && supported.includes(rawEffort) ? rawEffort : null,
    };
  }, [runtimeConfig]);

  const thinkingStorageKey =
    resolvedChatId && selectedProviderId && selectedModelId
      ? chatThinkingSettingsKey(
          resolvedChatId,
          selectedProviderId,
          selectedModelId,
        )
      : null;
  const thinkingSettingsGetterAvailable =
    typeof chatApi.getChatModelThinkingSettings === "function";
  const storedThinkingEntry = useChatModelThinkingSettingsStore((state) =>
    thinkingStorageKey ? state.entries[thinkingStorageKey] : undefined,
  );
  const thinkingRequestLoading = useChatModelThinkingSettingsStore((state) =>
    thinkingStorageKey ? Boolean(state.loading[thinkingStorageKey]) : false,
  );
  const loadThinkingSettings = useChatModelThinkingSettingsStore(
    (state) => state.loadSettings,
  );
  const setThinkingSettings = useChatModelThinkingSettingsStore(
    (state) => state.setSettings,
  );

  useEffect(() => {
    if (
      !resolvedChatId ||
      !selectedProviderId ||
      !selectedModelId ||
      !thinkingStorageKey ||
      !thinkingSettingsGetterAvailable
    ) {
      return;
    }
    loadThinkingSettings(
      resolvedChatId,
      selectedProviderId,
      selectedModelId,
    ).catch((err) => {
      console.error("ModelSelector: failed to load thinking settings", err);
    });
  }, [
    resolvedChatId,
    selectedProviderId,
    selectedModelId,
    thinkingStorageKey,
    thinkingSettingsGetterAvailable,
    loadThinkingSettings,
    thinkingScopeVersion,
  ]);

  const effectiveThinking =
    pendingChange?.kind === "thinking" &&
    pendingChange.providerId === selectedProviderId &&
    pendingChange.modelId === selectedModelId
      ? pendingChange.settings
      : storedThinkingEntry?.settings ?? defaultThinkingSettings;
  const waitingForThinkingSettings = Boolean(
    resolvedChatId &&
      thinkingStorageKey &&
      thinkingSettingsGetterAvailable &&
      storedThinkingEntry === undefined &&
      thinkingRequestLoading,
  );

  const saveChange = async (change: ModelChange) => {
    let key = visibleKey;
    let failureKey = visibleKey;
    const isScopeCurrent = () =>
      useChatModelSelectionStore.getState().scopeVersion ===
        scope.selectionVersion &&
      useChatModelThinkingSettingsStore.getState().scopeVersion ===
        scope.thinkingVersion;
    if (!isScopeCurrent() || operationsRef.current.get(key)?.scope === scope) {
      return;
    }

    const entry: SaveOperation = { scope, change };
    const updateOperations = (
      update: (next: Map<OperationKey, SaveOperation>) => void,
    ) => {
      const next = new Map(operationsRef.current);
      update(next);
      operationsRef.current = next;
      setOperations(next);
    };
    const ownsOperation = () =>
      operationsRef.current.get(key) === entry && isScopeCurrent();

    updateOperations((next) => next.set(key, entry));

    // Bind the save before the parent publishes the resolved Chat ID.
    const bindDraft = (targetChatId: string) => {
      if (!ownsOperation() || key === targetChatId) return;
      failureKey = targetChatId;
      if (visibleKeyRef.current === draftIdentity) {
        visibleKeyRef.current = targetChatId;
        setDraft({ identity: draftIdentity, chatId: targetChatId, scope });
      }
      if (operationsRef.current.get(targetChatId)?.scope === scope) return;
      updateOperations((next) => {
        next.delete(key);
        next.set(targetChatId, entry);
      });
      key = targetChatId;
    };

    try {
      const id = resolvedChatId ?? (await onEnsureChatId?.(bindDraft));
      if (!ownsOperation()) return;
      if (!id) {
        throw new Error(
          t("modelSelector.missingChat", "当前会话尚未保存，无法保存模型配置"),
        );
      }
      bindDraft(id);
      if (key !== id) {
        throw new Error(
          t(
            "modelSelector.saveInProgress",
            "当前会话正在保存模型配置，请稍后重试",
          ),
        );
      }

      if (change.kind === "thinking") {
        const { providerId, modelId, settings, updates } = change;
        const view = await chatApi.updateChatModelThinkingSettings(id, {
          provider_id: providerId,
          model: modelId,
          ...updates,
        });
        if (!ownsOperation()) return;
        setThinkingSettings(
          id,
          providerId,
          modelId,
          view?.settings ?? settings,
          Boolean(view?.saved ?? true),
          scope.thinkingVersion,
        );
      } else {
        const saved = await chatApi.updateChatModelSelection(
          id,
          change.selection,
        );
        if (!ownsOperation()) return;
        setSelection(
          id,
          saved.model_selection ?? change.selection,
          scope.selectionVersion,
        );
        try {
          await loadModelData({ scope: "effective" });
        } catch (err) {
          console.error("ModelSelector: failed to refresh model data", err);
        }
        if (ownsOperation()) {
          window.dispatchEvent(new CustomEvent("model-switched"));
        }
      }
    } catch (err) {
      if (!ownsOperation() || visibleKeyRef.current !== failureKey) return;
      message.error(
        err instanceof Error
          ? err.message
          : change.kind === "thinking"
          ? t("modelSelector.saveThinkingFailed", "保存思考设置失败")
          : t("modelSelector.switchFailed"),
      );
    } finally {
      if (ownsOperation()) updateOperations((next) => next.delete(key));
    }
  };

  const updateThinkingSettings = (
    updates: Partial<ChatModelThinkingSettings>,
  ) => {
    if (
      waitingForThinkingSettings ||
      thinkingRequestLoading ||
      !selectedProviderId ||
      !selectedModelId
    ) {
      return;
    }
    return saveChange({
      kind: "thinking",
      providerId: selectedProviderId,
      modelId: selectedModelId,
      settings: { ...effectiveThinking, ...updates },
      updates,
    });
  };

  // Display label for trigger button
  const selectedModelName = (() => {
    if (!selectedProviderId || !selectedModelId)
      return t("modelSelector.selectModel");
    const selectedModel = eligibleModels.find(
      (item) =>
        item.providerId === selectedProviderId &&
        item.model.id === selectedModelId,
    );
    if (selectedModel)
      return selectedModel.model.name || selectedModel.model.id;
    return selectedModelId;
  })();

  const handleOpenChange = useCallback(
    async (next: boolean) => {
      setOpen(next);
      if (next) {
        // Re-fetch active model and Chat selection every time the dropdown opens
        try {
          await loadModelData({ scope: "effective" });
        } catch {
          // ignore
        }
        if (resolvedChatId) {
          try {
            await loadSelection(resolvedChatId, { force: true });
          } catch {
            // ignore
          }
        }
        if (
          resolvedChatId &&
          selectedProviderId &&
          selectedModelId &&
          thinkingSettingsGetterAvailable
        ) {
          try {
            await loadThinkingSettings(
              resolvedChatId,
              selectedProviderId,
              selectedModelId,
              { force: true },
            );
          } catch {
            // ignore
          }
        }
      }
    },
    [
      resolvedChatId,
      loadModelData,
      loadSelection,
      loadThinkingSettings,
      selectedModelId,
      selectedProviderId,
      thinkingSettingsGetterAvailable,
    ],
  );

  const handleSelect = (providerId: string, modelId: string) => {
    if (
      providerId === explicitSelection?.provider_id &&
      modelId === explicitSelection.model
    ) {
      return;
    }
    return saveChange({
      kind: "selection",
      selection: { provider_id: providerId, model: modelId },
    });
  };

  const supportsSwitch = runtimeConfig?.supports_enable_thinking ?? false;
  const supportedEfforts = runtimeConfig?.supported_reasoning_efforts ?? [];
  const modelDefaultThinking = runtimeConfig?.default_enable_thinking ?? null;
  const capabilitiesKnown = runtimeConfig !== null || providers.length > 0;
  const switchMismatch =
    capabilitiesKnown &&
    effectiveThinking.enable_thinking != null &&
    effectiveThinking.enable_thinking !== modelDefaultThinking &&
    !supportsSwitch;
  const effortMismatch =
    capabilitiesKnown &&
    effectiveThinking.reasoning_effort != null &&
    !supportedEfforts.includes(effectiveThinking.reasoning_effort);
  const hasThinkingConfiguration =
    supportsSwitch ||
    supportedEfforts.length > 0 ||
    switchMismatch ||
    effortMismatch;
  const controlsDisabled =
    saving || waitingForThinkingSettings || thinkingRequestLoading;
  const reasoningEffortDisabled =
    controlsDisabled || effectiveThinking.enable_thinking === false;
  const chosenReasoningEffort = effectiveThinking.reasoning_effort;
  const effortLabel = (effort: ReasoningEffort) =>
    t(REASONING_EFFORT_LABEL_KEYS[effort], REASONING_EFFORT_LABELS[effort]);
  const reasoningHint = chosenReasoningEffort
    ? t(
        REASONING_EFFORT_HINT_KEYS[chosenReasoningEffort],
        REASONING_EFFORT_HINTS[chosenReasoningEffort],
      )
    : t("modelSelector.selectThinkingEffort", "请选择思考强度");

  const dropdownContent = (
    <div
      className={`${styles.panel} ${
        hasThinkingConfiguration ? styles.panelWithConfig : ""
      }`}
      onClick={(event) => event.stopPropagation()}
    >
      {loading ? (
        <div className={styles.spinWrapper}>
          <Spin size="small" />
        </div>
      ) : eligibleModels.length === 0 ? (
        <div className={styles.emptyTip}>
          {t("modelSelector.noConfiguredModels")}
        </div>
      ) : (
        <div className={styles.modelList}>
          {eligibleModels.map(({ providerId, providerName, model }) => {
            const isActive =
              providerId === selectedProviderId && model.id === selectedModelId;
            return (
              <button
                key={`${providerId}:${model.id}`}
                type="button"
                className={`${styles.modelCard} ${
                  isActive ? styles.modelCardActive : ""
                }`}
                aria-pressed={isActive}
                disabled={saving}
                onClick={() => handleSelect(providerId, model.id)}
              >
                <img
                  className={styles.modelIcon}
                  src={getModelIcon(model.id, providerId)}
                  alt=""
                />
                <span className={styles.modelIdentity}>
                  <span className={styles.modelId}>{model.id}</span>
                  <span className={styles.modelMetadata}>
                    {providerName} · {model.name}
                  </span>
                </span>
                {isActive && <CheckOutlined className={styles.checkIcon} />}
              </button>
            );
          })}
        </div>
      )}
      {hasThinkingConfiguration && (
        <div
          className={styles.runtimeConfig}
          onClick={(event) => event.stopPropagation()}
        >
          <h3 className={styles.runtimeConfigTitle}>
            {t("modelSelector.settings", "模型配置")}
          </h3>
          {(supportsSwitch ||
            (switchMismatch && modelDefaultThinking === null)) && (
            <div className={styles.runtimeConfigRow}>
              <span>{t("modelSelector.thinkingMode", "思考模式")}</span>
              <Switch
                size="small"
                checked={Boolean(effectiveThinking.enable_thinking)}
                disabled={controlsDisabled || !supportsSwitch}
                onChange={(checked) =>
                  updateThinkingSettings({ enable_thinking: checked })
                }
              />
            </div>
          )}
          {switchMismatch && (
            <div className={styles.reasoningHint}>
              <span>
                {`${t("modelSelector.savedThinkingMode", "已保存思考模式")}：${
                  effectiveThinking.enable_thinking
                    ? t("modelSelector.on", "开启")
                    : t("modelSelector.off", "关闭")
                }（${t("modelSelector.mismatch", "不匹配")}）`}
              </span>
              <Button
                type="link"
                size="small"
                disabled={controlsDisabled}
                onClick={() =>
                  updateThinkingSettings({
                    enable_thinking: modelDefaultThinking,
                  })
                }
              >
                {modelDefaultThinking === null
                  ? t("modelSelector.clearMismatch", "清除不匹配设置")
                  : t(
                      "modelSelector.restoreDefaultThinking",
                      "使用模型当前的默认思考状态",
                    )}
              </Button>
            </div>
          )}
          {(supportedEfforts.length > 0 || effortMismatch) && (
            <div className={styles.reasoningSection}>
              <span className={styles.reasoningLabel}>
                {t("modelSelector.thinkingEffort", "思考强度")}
              </span>
              {!supportsSwitch &&
                !switchMismatch &&
                effectiveThinking.enable_thinking === false && (
                  <div className={styles.reasoningHint}>
                    {t("modelSelector.thinkingDisabledHint", "当前思考已关闭")}
                  </div>
                )}
              <div className={styles.reasoningOptions}>
                {supportedEfforts.map((effort) => (
                  <Button
                    key={effort}
                    type={
                      chosenReasoningEffort === effort ? "primary" : "default"
                    }
                    aria-pressed={chosenReasoningEffort === effort}
                    disabled={reasoningEffortDisabled}
                    className={styles.reasoningOption}
                    onClick={() =>
                      updateThinkingSettings({ reasoning_effort: effort })
                    }
                  >
                    {effortLabel(effort)}
                  </Button>
                ))}
                {effortMismatch &&
                  effectiveThinking.reasoning_effort != null && (
                    <Button
                      key={`mismatch-${effectiveThinking.reasoning_effort}`}
                      type="primary"
                      aria-pressed={true}
                      disabled
                      className={styles.reasoningOption}
                    >
                      {`${effortLabel(effectiveThinking.reasoning_effort)}（${t(
                        "modelSelector.mismatch",
                        "不匹配",
                      )}）`}
                    </Button>
                  )}
              </div>
              <span className={styles.reasoningHint}>{reasoningHint}</span>
              {effortMismatch && effectiveThinking.reasoning_effort != null && (
                <div className={styles.reasoningHint}>
                  <span>
                    {`${t(
                      "modelSelector.savedThinkingEffort",
                      "已保存思考强度",
                    )}：${effortLabel(effectiveThinking.reasoning_effort)}（${t(
                      "modelSelector.mismatch",
                      "不匹配",
                    )}）`}
                  </span>
                  <Button
                    type="link"
                    size="small"
                    disabled={controlsDisabled}
                    onClick={() =>
                      updateThinkingSettings({ reasoning_effort: null })
                    }
                  >
                    {t("modelSelector.clearMismatch", "清除不匹配设置")}
                  </Button>
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );

  return (
    <Dropdown
      open={open}
      onOpenChange={handleOpenChange}
      dropdownRender={() => dropdownContent}
      trigger={["click"]}
      placement="bottomLeft"
    >
      <Tooltip title={t("chat.modelSelectTooltip")} mouseEnterDelay={0.5}>
        <div
          className={[styles.trigger, open ? styles.triggerActive : ""].join(
            " ",
          )}
        >
          {saving && (
            <LoadingOutlined style={{ fontSize: 11, color: "#3769FC" }} />
          )}
          <span className={styles.triggerName}>{selectedModelName}</span>
          <SparkDownLine
            className={[
              styles.triggerArrow,
              open ? styles.triggerArrowOpen : "",
            ].join(" ")}
          />
        </div>
      </Tooltip>
    </Dropdown>
  );
}
