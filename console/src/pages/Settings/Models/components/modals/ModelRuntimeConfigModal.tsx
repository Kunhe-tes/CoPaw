import { useEffect, useState } from "react";
import {
  Checkbox,
  Form,
  InputNumber,
  Modal,
  Radio,
  Select,
  Switch,
} from "@agentscope-ai/design";
import type {
  ModelRuntimeConfig,
  ProviderInfo,
  ReasoningEffort,
} from "../../../../../api/types";
import api from "../../../../../api";
import { useTranslation } from "react-i18next";
import { useAppMessage } from "../../../../../hooks/useAppMessage";
import styles from "../../index.module.less";

interface ModelRuntimeConfigModalProps {
  provider: ProviderInfo;
  modelId: string;
  open: boolean;
  onClose: () => void;
  onBack?: () => void;
  onSaved?: () => void | Promise<void>;
}

export function ModelRuntimeConfigModal({
  provider,
  modelId,
  open,
  onClose,
  onBack,
  onSaved,
}: ModelRuntimeConfigModalProps) {
  const { t } = useTranslation();
  const { message } = useAppMessage();
  const [saving, setSaving] = useState(false);
  const [loading, setLoading] = useState(false);
  const [form] = Form.useForm<ModelRuntimeConfig>();
  const supportedReasoningEfforts =
    Form.useWatch("supported_reasoning_efforts", form) ?? [];
  const defaultReasoningEffort = Form.useWatch(
    "default_reasoning_effort",
    form,
  );
  const maxInputLength = Form.useWatch("max_input_length", form);
  const maxOutputLength = Form.useWatch("max_output_length", form);
  const modelName = [
    ...(provider.models ?? []),
    ...(provider.extra_models ?? []),
  ].find((model) => model.id === modelId)?.name;

  useEffect(() => {
    if (
      defaultReasoningEffort &&
      !supportedReasoningEfforts.includes(defaultReasoningEffort)
    ) {
      form.setFieldValue("default_reasoning_effort", null);
    }
  }, [defaultReasoningEffort, form, supportedReasoningEfforts]);

  useEffect(() => {
    if (!open) return;
    setLoading(true);
    api
      .getModelRuntimeConfig(provider.id, modelId)
      .then((config) =>
        form.setFieldsValue({
          ...config,
          default_enable_thinking: config.default_enable_thinking ?? null,
          default_reasoning_effort:
            config.default_reasoning_effort ?? config.reasoning_effort ?? null,
          supported_reasoning_efforts: config.supported_reasoning_efforts ?? [],
        }),
      )
      .catch((error) => {
        message.error(
          error instanceof Error
            ? error.message
            : t("models.failedToSaveConfig"),
        );
        onClose();
      })
      .finally(() => setLoading(false));
  }, [form, message, modelId, onClose, open, provider.id, t]);

  const handleSave = async () => {
    try {
      const values = await form.validateFields();
      setSaving(true);
      const supportedEfforts = values.supported_reasoning_efforts ?? [];
      const defaultEffort = values.default_reasoning_effort ?? null;
      await api.updateModelRuntimeConfig(provider.id, modelId, {
        ...values,
        default_reasoning_effort:
          defaultEffort && !supportedEfforts.includes(defaultEffort)
            ? null
            : defaultEffort,
      });
      message.success(t("models.configurationSaved", { name: modelId }));
      onClose();
      try {
        await onSaved?.();
      } catch (error) {
        console.error(
          "ModelRuntimeConfigModal: failed to refresh model data",
          error,
        );
      }
    } catch (error) {
      if (error && typeof error === "object" && "errorFields" in error) return;
      message.error(
        error instanceof Error ? error.message : t("models.failedToSaveConfig"),
      );
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal
      rootClassName={`console-management-modal ${styles.runtimeConfigModal}`}
      title={
        <div className={styles.runtimeConfigTitle}>
          <span className={styles.runtimeConfigHeading}>
            {t("models.modelRuntimeConfig", "模型运行配置")}
          </span>
          <div className={styles.runtimeConfigIdentity}>
            <span className={styles.runtimeConfigProviderName}>
              {provider.name}
            </span>
            <span className={styles.runtimeConfigIdentityDivider}>/</span>
            <span className={styles.runtimeConfigModelName}>
              {modelName || modelId}
            </span>
            <span className={styles.runtimeConfigModelId}>{modelId}</span>
          </div>
        </div>
      }
      open={open}
      onCancel={onBack ?? onClose}
      onOk={handleSave}
      confirmLoading={saving || loading}
      okText={t("common.confirm", "确定")}
      cancelText={
        onBack
          ? t("models.backToModelList", "返回模型列表")
          : t("models.cancel")
      }
      width={760}
      destroyOnHidden
    >
      <Form form={form} layout="vertical" className={styles.runtimeConfigForm}>
        <section className={styles.runtimeConfigSection}>
          <div className={styles.runtimeConfigSectionHeader}>
            <div className={styles.runtimeConfigSectionTitle}>
              {t("models.modelLimits", "长度限制")}
            </div>
            <div className={styles.runtimeConfigSectionHint}>
              {t("models.tokenUnitHint", "单位为 Token")}
            </div>
          </div>
          <div className={styles.runtimeConfigLimitGrid}>
            <Form.Item
              label={t("models.maxInputLength", "最大输入长度")}
              extra={t(
                "models.inputLengthDefaultHint",
                "未设置时使用默认预算 131,072 Token",
              )}
            >
              <div>
                <Form.Item name="max_input_length" noStyle>
                  <InputNumber
                    className={styles.runtimeConfigInput}
                    min={1}
                    precision={0}
                    placeholder={t("models.systemDefault", "系统默认")}
                  />
                </Form.Item>
                <div className={styles.runtimeConfigPresets}>
                  {[65536, 131072, 262144, 409600].map((value) => (
                    <button
                      key={value}
                      type="button"
                      className={`${styles.runtimeConfigPreset} ${
                        maxInputLength === value ? styles.runtimeConfigPresetActive : ""
                      }`}
                      onClick={() =>
                        form.setFieldsValue({ max_input_length: value })
                      }
                    >
                      {value / 1024}K
                    </button>
                  ))}
                </div>
              </div>
            </Form.Item>
            <Form.Item
              label={t("models.maxOutputLength", "最大输出长度")}
              extra={t(
                "models.outputLengthDefaultHint",
                "未设置时不向模型请求设置输出上限",
              )}
            >
              <div>
                <Form.Item name="max_output_length" noStyle>
                  <InputNumber
                    className={styles.runtimeConfigInput}
                    min={1}
                    precision={0}
                    placeholder={t("models.noLimitConfigured", "未设置")}
                  />
                </Form.Item>
                <div className={styles.runtimeConfigPresets}>
                  {[8192, 16384, 32768, 65536].map((value) => (
                    <button
                      key={value}
                      type="button"
                      className={`${styles.runtimeConfigPreset} ${
                        maxOutputLength === value ? styles.runtimeConfigPresetActive : ""
                      }`}
                      onClick={() =>
                        form.setFieldsValue({ max_output_length: value })
                      }
                    >
                      {value / 1024}K
                    </button>
                  ))}
                </div>
              </div>
            </Form.Item>
          </div>
        </section>

        <section className={styles.runtimeConfigSection}>
          <div className={styles.runtimeConfigSectionHeader}>
            <div className={styles.runtimeConfigSectionTitle}>
              {t("models.generationParameters", "生成参数")}
            </div>
            <div className={styles.runtimeConfigSectionHint}>
              {t("models.generationParametersHint", "留空时由模型服务决定")}
            </div>
          </div>
          <div className={styles.runtimeConfigGenerationGrid}>
            <Form.Item name="temperature" label="Temperature">
              <InputNumber
                className={styles.runtimeConfigInput}
                min={0}
                step={0.1}
              />
            </Form.Item>
            <Form.Item name="top_p" label="Top P">
              <InputNumber
                className={styles.runtimeConfigInput}
                min={0}
                max={1}
                step={0.01}
              />
            </Form.Item>
            <Form.Item name="top_k" label="Top K">
              <InputNumber
                className={styles.runtimeConfigInput}
                min={0}
                precision={0}
              />
            </Form.Item>
          </div>
        </section>

        <section className={styles.runtimeConfigSection}>
          <div className={styles.runtimeConfigSectionHeader}>
            <div className={styles.runtimeConfigSectionTitle}>
              {t("models.reasoningCapabilities", "思考能力")}
            </div>
            <div className={styles.runtimeConfigSectionHint}>
              {t(
                "models.reasoningCapabilitiesHint",
                "声明模型能力，并设置默认思考配置",
              )}
            </div>
          </div>
          <div className={styles.runtimeConfigThinkingRow}>
            <div>
              <div className={styles.runtimeConfigControlLabel}>
                {t("models.supportsThinkingSwitch", "支持思考模式开关")}
              </div>
            </div>
            <Form.Item
              name="supports_enable_thinking"
              valuePropName="checked"
              noStyle
            >
              <Switch />
            </Form.Item>
          </div>
          <Form.Item
            name="default_enable_thinking"
            label={t("models.defaultThinkingState", "默认思考")}
            extra={t(
              "models.defaultThinkingStateHint",
              "留空时沿用原设置。已有 Chat 的思考状态优先。",
            )}
          >
            <Radio.Group
              options={[
                { value: true, label: t("modelSelector.on", "开启") },
                { value: false, label: t("modelSelector.off", "关闭") },
              ]}
            />
          </Form.Item>
          <Form.Item
            name="supported_reasoning_efforts"
            className={styles.runtimeConfigReasoning}
            label={t("models.reasoningEfforts", "支持的思考强度")}
            extra={t(
              "models.reasoningEffortsHint",
              "选择模型可接受的等级，默认强度必须属于已选等级",
            )}
          >
            <Checkbox.Group className={styles.runtimeConfigReasoningGroup}>
              {(["low", "medium", "high", "max"] as const).map((effort) => (
                <Checkbox
                  key={effort}
                  className={styles.runtimeConfigReasoningOption}
                  value={effort}
                >
                  {effort === "low"
                    ? "低"
                    : effort === "medium"
                      ? "中"
                      : effort === "high"
                        ? "高"
                        : "极高"}
                </Checkbox>
              ))}
            </Checkbox.Group>
          </Form.Item>
          <Form.Item
            name="default_reasoning_effort"
            label={t("models.defaultReasoningEffort", "默认思考强度")}
            extra={t(
              "models.defaultReasoningEffortHint",
              "仅用于初始化 Chat 首次使用该模型时的思考强度，已有 Chat 设置优先",
            )}
          >
            <Select
              allowClear
              placeholder={t("models.noDefault", "未设置")}
              options={([
                { value: "low", label: "低" },
                { value: "medium", label: "中" },
                { value: "high", label: "高" },
                { value: "max", label: "极高" },
              ] as { value: ReasoningEffort; label: string }[]).filter(
                (option) => supportedReasoningEfforts.includes(option.value),
              )}
            />
          </Form.Item>
        </section>
      </Form>
    </Modal>
  );
}
