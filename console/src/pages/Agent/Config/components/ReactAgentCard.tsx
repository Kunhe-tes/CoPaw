import { Form, InputNumber, Card } from "@agentscope-ai/design";
import { useTranslation } from "react-i18next";
import styles from "../index.module.less";

interface ReactAgentCardProps {
  extra?: React.ReactNode;
}

export function ReactAgentCard({ extra }: ReactAgentCardProps) {
  const { t } = useTranslation();
  return (
    <Card
      className={styles.formCard}
      title={t("agentConfig.reactAgentTitle")}
      extra={extra}
    >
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
    </Card>
  );
}
