import { useEffect, useState } from "react";
import { Button, Form, Tooltip } from "@agentscope-ai/design";
import { Drawer } from "antd";
import { SendOutlined } from "@ant-design/icons";
import { useTranslation } from "react-i18next";
import { useAgentConfig } from "./useAgentConfig.tsx";
import {
  ReactAgentCard,
  LlmRetryCard,
  QueryRetryCard,
  LlmRateLimiterCard,
  ContextCompactCard,
  MemorySummaryCard,
  DistributeModal,
} from "./components";
import { PageHeader } from "@/components/PageHeader";
import {
  useProviderModelStore,
  type ProviderModelData,
} from "@/stores/providerModelStore";
import styles from "./index.module.less";
import { usePersonalAnswerClosure } from "./usePersonalAnswerClosure";
import { PersonalAnswerClosureControl } from "./PersonalAnswerClosureControl";
import { getPersonalAnswerClosureSummary } from "./personalAnswerClosureSummary";

/** 配置组 key → 中文显示名称映射 */
const CONFIG_GROUP_LABELS: Record<string, string> = {
  react_agent: "React Agent 配置",
  llm_retry: "LLM 重试配置",
  query_retry: "Query 重试配置",
  llm_rate_limiter: "LLM 限流配置",
  context_compact: "上下文压缩配置",
  memory_summary: "记忆摘要配置",
};

const DEFAULT_MODEL_INPUT_LENGTH = 131_072;

type ConfigSection = "conversation" | "answerClosure" | "model" | "context";

function AgentConfigPage() {
  const { t } = useTranslation();
  const {
    form,
    loading,
    saving,
    error,
    fetchConfig,
    handleSave,
    distributeModalOpen,
    currentConfigGroup,
    currentConfigGroupLabel,
    openDistributeModal,
    closeDistributeModal,
    canDistribute,
    syncContext,
    syncSubmission,
    validationTarget,
    clearValidationTarget,
  } = useAgentConfig();
  const [activeSection, setActiveSection] = useState<ConfigSection | null>(
    null,
  );
  const [openedSection, setOpenedSection] = useState<ConfigSection | null>(
    null,
  );
  const personalAnswerClosure = usePersonalAnswerClosure();

  const loadModelData = useProviderModelStore((state) => state.loadModelData);
  const modelScopeKey = JSON.stringify([
    syncContext.tenant_id,
    syncContext.source_id,
  ]);
  const [modelSnapshot, setModelSnapshot] = useState<{
    scopeKey: string;
    data: ProviderModelData;
  } | null>(null);

  useEffect(() => {
    let isCurrent = true;
    setModelSnapshot(null);
    void loadModelData({ scope: "effective" })
      .then((data) => {
        if (isCurrent) {
          setModelSnapshot({ scopeKey: modelScopeKey, data });
        }
      })
      .catch(() => {});
    return () => {
      isCurrent = false;
    };
  }, [loadModelData, modelScopeKey]);

  const modelData =
    modelSnapshot?.scopeKey === modelScopeKey ? modelSnapshot.data : undefined;
  const llmRetryEnabled = Form.useWatch("llm_retry_enabled", form) ?? true;
  const queryRetryEnabled =
    Form.useWatch(["query_retry", "enabled"], form) ?? false;
  const activeModel = modelData?.activeModels?.active_llm;
  const activeProvider = activeModel
    ? modelData?.providers.find(
        (provider) => provider.id === activeModel.provider_id,
      )
    : undefined;
  const configuredMaxInputLength = activeModel
    ? activeProvider?.model_configs?.[activeModel.model]?.max_input_length
    : undefined;
  const maxInputLength = configuredMaxInputLength ?? DEFAULT_MODEL_INPUT_LENGTH;

  const maxIters = Form.useWatch("max_iters", form);
  const llmRetries = Form.useWatch("llm_max_retries", form);
  const queryRetryMax = Form.useWatch(["query_retry", "max_retries"], form);
  const maxQpm = Form.useWatch("llm_max_qpm", form);
  const contextCompactEnabled = Form.useWatch(
    ["context_compact", "context_compact_enabled"],
    form,
  );
  const memorySummaryEnabled = Form.useWatch(
    ["memory_summary", "memory_summary_enabled"],
    form,
  );

  useEffect(() => {
    if (loading || !validationTarget) return;
    const firstPathSegment = validationTarget[0];
    const section =
      firstPathSegment === "max_iters"
        ? "conversation"
        : firstPathSegment === "context_compact" ||
          firstPathSegment === "memory_summary"
        ? "context"
        : "model";
    if (section !== activeSection) {
      setActiveSection(section);
      return;
    }
    if (section !== openedSection) return;
    const frame = window.requestAnimationFrame(() => {
      form.scrollToField(validationTarget);
      clearValidationTarget();
    });
    return () => window.cancelAnimationFrame(frame);
  }, [
    activeSection,
    clearValidationTarget,
    form,
    loading,
    openedSection,
    validationTarget,
  ]);

  if (loading) {
    return (
      <div className={styles.configPage}>
        <div className={styles.centerState}>
          <span className={styles.stateText}>{t("common.loading")}</span>
        </div>
      </div>
    );
  }

  if (error) {
    return (
      <div className={styles.configPage}>
        <div className={styles.centerState}>
          <span className={styles.stateTextError}>{error}</span>
          <Button size="small" onClick={fetchConfig} style={{ marginTop: 12 }}>
            {t("environments.retry")}
          </Button>
        </div>
      </div>
    );
  }

  const distributionAction = (group: keyof typeof CONFIG_GROUP_LABELS) =>
    canDistribute ? (
      <Tooltip title={t("agentConfig.distributeTooltip")}>
        <Button
          type="text"
          size="small"
          aria-label={`${t("agentConfig.distributeTooltip")} ${
            CONFIG_GROUP_LABELS[group]
          }`}
          icon={<SendOutlined />}
          onClick={() => openDistributeModal(group, CONFIG_GROUP_LABELS[group])}
        />
      </Tooltip>
    ) : null;

  const selectSection = (section: ConfigSection | null) => {
    clearValidationTarget();
    setActiveSection(section);
  };

  const trackDrawerOpen = (section: ConfigSection, open: boolean) => {
    setOpenedSection((current) =>
      open ? section : current === section ? null : current,
    );
  };

  return (
    <div className={styles.configPage}>
      <PageHeader
        parent={t("nav.runCenter")}
        current={t("agentConfig.title")}
      />
      <div className={styles.pageContent}>
        <Form form={form} layout="vertical" className={styles.form}>
          <div className={styles.workbench}>
            <section aria-labelledby="runtime-conversation-heading">
              <h2
                id="runtime-conversation-heading"
                className={styles.sectionHeading}
              >
                对话与执行
              </h2>
              <button
                type="button"
                className={styles.capabilityCard}
                onClick={() => selectSection("conversation")}
              >
                <span className={styles.capabilityTitle}>最大迭代次数</span>
                <span className={styles.capabilityDescription}>
                  控制智能体在一次请求中的推理与行动轮数。
                </span>
                <span className={styles.capabilitySummary}>
                  当前 {maxIters ?? "—"} 次迭代
                </span>
                <span className={styles.cardAction}>查看与编辑 ›</span>
              </button>
              <button
                type="button"
                className={styles.capabilityCard}
                onClick={() => selectSection("answerClosure")}
              >
                <span className={styles.capabilityTitle}>回答闭环判定</span>
                <span className={styles.capabilityDescription}>
                  设置本人新回答是否进行闭环判定。
                </span>
                <span className={styles.capabilitySummary}>
                  {getPersonalAnswerClosureSummary(
                    personalAnswerClosure.assessment,
                    personalAnswerClosure.loading,
                  )}
                </span>
                <span className={styles.cardAction}>查看与编辑 ›</span>
              </button>
            </section>
            <section aria-labelledby="runtime-model-heading">
              <h2 id="runtime-model-heading" className={styles.sectionHeading}>
                模型调用
              </h2>
              <button
                type="button"
                className={styles.capabilityCard}
                onClick={() => selectSection("model")}
              >
                <span className={styles.capabilityTitle}>重试与限流</span>
                <span className={styles.capabilityDescription}>
                  管理 LLM 重试、Query 重试和请求速率。
                </span>
                <span className={styles.capabilitySummary}>
                  LLM 重试{" "}
                  {llmRetryEnabled ? `${llmRetries ?? "—"} 次` : "关闭"} · Query{" "}
                  {queryRetryEnabled ? `${queryRetryMax ?? "—"} 次` : "关闭"} ·
                  QPM {maxQpm ?? "—"}
                </span>
                <span className={styles.cardAction}>查看与编辑 ›</span>
              </button>
            </section>
            <section aria-labelledby="runtime-context-heading">
              <h2
                id="runtime-context-heading"
                className={styles.sectionHeading}
              >
                上下文与记忆
              </h2>
              <button
                type="button"
                className={styles.capabilityCard}
                onClick={() => selectSection("context")}
              >
                <span className={styles.capabilityTitle}>压缩与记忆摘要</span>
                <span className={styles.capabilityDescription}>
                  管理上下文压缩和记忆摘要行为。
                </span>
                <span className={styles.capabilitySummary}>
                  上下文压缩 {contextCompactEnabled ? "已开启" : "已关闭"} ·
                  记忆摘要 {memorySummaryEnabled ? "已开启" : "已关闭"}
                </span>
                <span className={styles.cardAction}>查看与编辑 ›</span>
              </button>
            </section>
          </div>

          <Drawer
            open={activeSection === "conversation"}
            title="对话与执行配置"
            width={560}
            className={styles.configDrawer}
            destroyOnClose={false}
            forceRender
            onClose={() => selectSection(null)}
            afterOpenChange={(open) => trackDrawerOpen("conversation", open)}
          >
            <p className={styles.drawerDescription}>
              编辑当前工作区的智能体执行参数。
            </p>
            <ReactAgentCard extra={distributionAction("react_agent")} />
          </Drawer>
          <Drawer
            open={activeSection === "answerClosure"}
            title="回答闭环判定"
            width={560}
            className={styles.configDrawer}
            destroyOnClose={false}
            forceRender
            onClose={() => selectSection(null)}
          >
            <p className={styles.drawerDescription}>
              管理个人回答闭环判定偏好。
            </p>
            <div
              className={styles.personalAnswerInsertion}
              data-personal-answer-slot="true"
            >
              <PersonalAnswerClosureControl
                assessment={personalAnswerClosure.assessment}
                preference={personalAnswerClosure.preference}
                loading={personalAnswerClosure.loading}
                saving={personalAnswerClosure.saving}
                error={personalAnswerClosure.error}
                onPreferenceChange={personalAnswerClosure.setPreference}
                onSave={() => void personalAnswerClosure.save()}
                onRetry={() => void personalAnswerClosure.load()}
              />
            </div>
          </Drawer>
          <Drawer
            open={activeSection === "model"}
            title="模型调用配置"
            width={560}
            className={styles.configDrawer}
            destroyOnClose={false}
            forceRender
            onClose={() => selectSection(null)}
            afterOpenChange={(open) => trackDrawerOpen("model", open)}
          >
            <p className={styles.drawerDescription}>
              编辑重试策略和 LLM 请求限流参数。
            </p>
            <LlmRetryCard
              llmRetryEnabled={llmRetryEnabled}
              extra={distributionAction("llm_retry")}
            />
            <QueryRetryCard
              queryRetryEnabled={queryRetryEnabled}
              extra={distributionAction("query_retry")}
            />
            <LlmRateLimiterCard
              extra={distributionAction("llm_rate_limiter")}
            />
          </Drawer>
          <Drawer
            open={activeSection === "context"}
            title="上下文与记忆配置"
            width={560}
            className={styles.configDrawer}
            destroyOnClose={false}
            forceRender
            onClose={() => selectSection(null)}
            afterOpenChange={(open) => trackDrawerOpen("context", open)}
          >
            <p className={styles.drawerDescription}>
              编辑上下文容量阈值和记忆摘要设置。
            </p>
            <ContextCompactCard
              maxInputLength={maxInputLength}
              extra={distributionAction("context_compact")}
            />
            <MemorySummaryCard
              syncContext={syncContext}
              syncSubmission={syncSubmission}
              extra={distributionAction("memory_summary")}
            />
          </Drawer>
        </Form>
      </div>

      <div className={styles.footerActions}>
        <Button
          onClick={fetchConfig}
          disabled={saving}
          style={{ marginRight: 8 }}
        >
          {t("common.reset")}
        </Button>
        <Button type="primary" onClick={handleSave} loading={saving}>
          {t("common.save")}
        </Button>
      </div>

      <DistributeModal
        open={distributeModalOpen}
        configGroup={currentConfigGroup}
        configGroupLabel={currentConfigGroupLabel}
        onClose={closeDistributeModal}
        onSuccess={fetchConfig}
      />
    </div>
  );
}

export default AgentConfigPage;
