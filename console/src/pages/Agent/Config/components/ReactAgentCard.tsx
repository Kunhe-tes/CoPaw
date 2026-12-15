import { Form, InputNumber, Select, Card, Alert } from "@agentscope-ai/design";
import { useTranslation } from "react-i18next";
import styles from "../index.module.less";

const MEMORY_MANAGER_BACKEND_OPTIONS = [
  { value: "remelight", label: "ReMeLight" },
];

interface ReactAgentCardProps {
  extra?: React.ReactNode;
}

export function ReactAgentCard({
  extra,
}: ReactAgentCardProps) {
  const { t } = useTranslation();
  return (
    <Card className={styles.formCard} title={t("agentConfig.reactAgentTitle")} extra={extra}>
      <div className={styles.reactAgentRow}>
        <Form.Item
          label={t("agentConfig.maxIters")}
          name="max_iters"
          rules={[
            { required: true, message: t("agentConfig.maxItersRequired") },
            { type: "number", min: 1, message: t("agentConfig.maxItersMin") },
          ]}
          tooltip={t("agentConfig.maxItersTooltip")}
          className={styles.reactAgentField}
        >
          <InputNumber
            style={{ width: "100%" }}
            min={1}
            placeholder={t("agentConfig.maxItersPlaceholder")}
          />
        </Form.Item>
      </div>

      <Form.Item
        label={t("agentConfig.memoryManagerBackend")}
        name="memory_manager_backend"
        tooltip={t("agentConfig.memoryManagerBackendTooltip")}
      >
        <Select
          options={MEMORY_MANAGER_BACKEND_OPTIONS}
          style={{ width: "100%" }}
        />
      </Form.Item>
      <Alert
        type="warning"
        showIcon
        message={t("agentConfig.memoryManagerBackendRestartWarning")}
        style={{ marginBottom: 16 }}
      />
    </Card>
  );
}
