import { useEffect, useCallback, useRef, useMemo, useState } from "react";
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
  onEnsureChatId?: () => Promise<string | null>;
}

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
  const explicitSelection = useChatModelSelectionStore((state) =>
    chatId ? state.selections[chatId] ?? null : null,
  );
  const selectionScopeVersion = useChatModelSelectionStore(
    (state) => state.scopeVersion,
  );
  const thinkingScopeVersion = useChatModelThinkingSettingsStore(
    (state) => state.scopeVersion,
  );
  const loadSelection = useChatModelSelectionStore(
    (state) => state.loadSelection,
  );
  const setSelection = useChatModelSelectionStore(
    (state) => state.setSelection,
  );
  const [savingChatKeys, setSavingChatKeys] = useState<Set<string>>(
    () => new Set(),
  );
  const [open, setOpen] = useState(false);
  const [pendingSelection, setPendingSelection] = useState<{
    ownerChatId: string | null;
    targetChatId: string | null;
    selection: ChatModelSelection;
  } | null>(null);
  const [pendingThinking, setPendingThinking] = useState<{
    key: string;
    settings: ChatModelThinkingSettings;
  } | null>(null);
  const savingChatKeysRef = useRef(new Set<string>());
  const currentChatKey = chatId ?? "draft";
  const saving = savingChatKeys.has(currentChatKey);
  const { message } = useAppMessage();

  const fetchData = useCallback(async () => {
    try {
      // Use tenant-level scope (agent scope deprecated)
      await loadModelData({ scope: "effective" });
    } catch (err) {
      console.error("ModelSelector: failed to load data", err);
    }
    if (!chatId) return;
    try {
      await loadSelection(chatId);
    } catch (err) {
      console.error("ModelSelector: failed to load chat model", err);
    }
  }, [chatId, loadModelData, loadSelection, selectionScopeVersion]);

  useEffect(() => {
    if (!savingChatKeysRef.current.has(currentChatKey)) {
      setPendingSelection((pending) =>
        pending &&
        pending.ownerChatId !== chatId &&
        pending.targetChatId !== chatId
          ? null
          : pending,
      );
    }
    fetchData();
  }, [chatId, currentChatKey, fetchData]);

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
      if (chatId) loadSelection(chatId, { force: true }).catch(() => {});
    }
  }, [chatId, loadModelData, loadSelection, location.pathname]);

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
  const pendingSelectionApplies = Boolean(
    pendingSelection &&
      (pendingSelection.ownerChatId === chatId ||
        pendingSelection.targetChatId === chatId),
  );
  const selectedSelection = pendingSelectionApplies
    ? pendingSelection?.selection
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
      enable_thinking: runtimeConfig.supports_enable_thinking
        ? runtimeConfig.enable_thinking
        : null,
      reasoning_effort:
        rawEffort !== null && supported.includes(rawEffort) ? rawEffort : null,
    };
  }, [runtimeConfig]);

  const thinkingStorageKey =
    chatId && selectedProviderId && selectedModelId
      ? chatThinkingSettingsKey(chatId, selectedProviderId, selectedModelId)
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
    setPendingSelection(null);
    setPendingThinking(null);
  }, [selectionScopeVersion, thinkingScopeVersion]);

  useEffect(() => {
    if (
      !chatId ||
      !selectedProviderId ||
      !selectedModelId ||
      !thinkingStorageKey ||
      !thinkingSettingsGetterAvailable
    ) {
      return;
    }
    loadThinkingSettings(chatId, selectedProviderId, selectedModelId).catch(
      (err) => {
        console.error("ModelSelector: failed to load thinking settings", err);
      },
    );
  }, [
    chatId,
    selectedProviderId,
    selectedModelId,
    thinkingStorageKey,
    thinkingSettingsGetterAvailable,
    loadThinkingSettings,
    thinkingScopeVersion,
  ]);

  const displayThinkingKey = `${chatId ?? "draft"}:${
    selectedProviderId ?? ""
  }:${selectedModelId ?? ""}`;
  const baseThinkingSettings =
    storedThinkingEntry?.settings ?? defaultThinkingSettings;
  const effectiveThinking =
    pendingThinking?.key === displayThinkingKey
      ? pendingThinking.settings
      : baseThinkingSettings;
  const waitingForThinkingSettings = Boolean(
    chatId &&
      thinkingStorageKey &&
      thinkingSettingsGetterAvailable &&
      storedThinkingEntry === undefined &&
      thinkingRequestLoading,
  );

  const updateThinkingSettings = useCallback(
    async (updates: Partial<ChatModelThinkingSettings>) => {
      if (
        savingChatKeysRef.current.has(currentChatKey) ||
        waitingForThinkingSettings ||
        thinkingRequestLoading ||
        !selectedProviderId ||
        !selectedModelId
      ) {
        return;
      }
      const displayKey = displayThinkingKey;
      const operationChatKey = currentChatKey;
      const requestScopeVersion = thinkingScopeVersion;
      const previous = effectiveThinking;
      const optimistic = { ...previous, ...updates };
      setPendingThinking({ key: displayKey, settings: optimistic });
      savingChatKeysRef.current.add(operationChatKey);
      setSavingChatKeys(new Set(savingChatKeysRef.current));
      try {
        let targetChatId = chatId;
        if (!targetChatId && onEnsureChatId) {
          targetChatId = await onEnsureChatId();
        }
        if (!targetChatId) {
          throw new Error(
            t(
              "modelSelector.missingChat",
              "当前会话尚未保存，无法保存思考设置",
            ),
          );
        }
        if (
          requestScopeVersion !==
          useChatModelThinkingSettingsStore.getState().scopeVersion
        ) {
          return;
        }
        const view = await chatApi.updateChatModelThinkingSettings(
          targetChatId,
          {
            provider_id: selectedProviderId,
            model: selectedModelId,
            ...updates,
          },
        );
        if (
          requestScopeVersion !==
          useChatModelThinkingSettingsStore.getState().scopeVersion
        ) {
          return;
        }
        const savedSettings = view?.settings ?? optimistic;
        setThinkingSettings(
          targetChatId,
          selectedProviderId,
          selectedModelId,
          savedSettings,
          Boolean(view?.saved ?? true),
          requestScopeVersion,
        );
        if (chatId === targetChatId) {
          setPendingThinking(null);
        } else {
          setPendingThinking({
            key: displayKey,
            settings: savedSettings,
          });
        }
      } catch (err) {
        setPendingThinking((pending) =>
          pending?.key === displayKey ? null : pending,
        );
        message.error(
          err instanceof Error
            ? err.message
            : t("modelSelector.saveThinkingFailed", "保存思考设置失败"),
        );
      } finally {
        savingChatKeysRef.current.delete(operationChatKey);
        setSavingChatKeys(new Set(savingChatKeysRef.current));
      }
    },
    [
      chatId,
      currentChatKey,
      displayThinkingKey,
      effectiveThinking,
      message,
      onEnsureChatId,
      selectedModelId,
      selectedProviderId,
      setThinkingSettings,
      t,
      thinkingRequestLoading,
      thinkingScopeVersion,
      waitingForThinkingSettings,
    ],
  );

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
        if (chatId) {
          try {
            await loadSelection(chatId, { force: true });
          } catch {
            // ignore
          }
        }
        if (
          chatId &&
          selectedProviderId &&
          selectedModelId &&
          thinkingSettingsGetterAvailable
        ) {
          try {
            await loadThinkingSettings(
              chatId,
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
      chatId,
      loadModelData,
      loadSelection,
      loadThinkingSettings,
      selectedModelId,
      selectedProviderId,
      thinkingSettingsGetterAvailable,
    ],
  );

  const handleSelect = async (providerId: string, modelId: string) => {
    const operationChatKey = currentChatKey;
    if (savingChatKeysRef.current.has(operationChatKey)) return;
    if (
      explicitSelection &&
      providerId === explicitSelection.provider_id &&
      modelId === explicitSelection.model
    ) {
      return;
    }
    const nextSelection: ChatModelSelection = {
      provider_id: providerId,
      model: modelId,
    };
    const requestScopeVersion = selectionScopeVersion;
    savingChatKeysRef.current.add(operationChatKey);
    setSavingChatKeys(new Set(savingChatKeysRef.current));
    setPendingSelection({
      ownerChatId: chatId,
      targetChatId: chatId,
      selection: nextSelection,
    });
    try {
      let targetChatId = chatId;
      if (!targetChatId && onEnsureChatId) {
        targetChatId = await onEnsureChatId();
      }
      if (!targetChatId) {
        throw new Error(
          t("modelSelector.missingChat", "当前会话尚未保存，无法选择模型"),
        );
      }
      if (
        requestScopeVersion !==
        useChatModelSelectionStore.getState().scopeVersion
      ) {
        return;
      }
      setPendingSelection({
        ownerChatId: chatId,
        targetChatId: targetChatId,
        selection: nextSelection,
      });
      const saved = await chatApi.updateChatModelSelection(
        targetChatId,
        nextSelection,
      );
      if (
        requestScopeVersion !==
        useChatModelSelectionStore.getState().scopeVersion
      ) {
        return;
      }
      const savedSelection = saved.model_selection ?? nextSelection;
      setSelection(targetChatId, savedSelection, requestScopeVersion);
      setPendingSelection(
        chatId
          ? null
          : {
              ownerChatId: null,
              targetChatId,
              selection: savedSelection,
            },
      );
      try {
        await loadModelData({ scope: "effective" });
      } catch (err) {
        // Saving succeeded; a stale refresh must not report a failed switch.
        console.error("ModelSelector: failed to refresh model data", err);
      }
      // Notify ChatPage to refresh multimodal capabilities
      window.dispatchEvent(new CustomEvent("model-switched"));
    } catch (err) {
      setPendingSelection((pending) =>
        pending?.ownerChatId === chatId || pending?.targetChatId === chatId
          ? null
          : pending,
      );
      const msg =
        err instanceof Error ? err.message : t("modelSelector.switchFailed");
      message.error(msg);
    } finally {
      savingChatKeysRef.current.delete(operationChatKey);
      setSavingChatKeys(new Set(savingChatKeysRef.current));
    }
  };

  const supportsSwitch = runtimeConfig?.supports_enable_thinking ?? false;
  const supportedEfforts = runtimeConfig?.supported_reasoning_efforts ?? [];
  const capabilitiesKnown = runtimeConfig !== null || providers.length > 0;
  const switchMismatch =
    capabilitiesKnown &&
    effectiveThinking.enable_thinking != null &&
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
          {(supportsSwitch || switchMismatch) && (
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
                  updateThinkingSettings({ enable_thinking: null })
                }
              >
                {t("modelSelector.clearMismatch", "清除不匹配设置")}
              </Button>
            </div>
          )}
          {(supportedEfforts.length > 0 || effortMismatch) && (
            <div className={styles.reasoningSection}>
              <span className={styles.reasoningLabel}>
                {t("modelSelector.thinkingEffort", "思考强度")}
              </span>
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
