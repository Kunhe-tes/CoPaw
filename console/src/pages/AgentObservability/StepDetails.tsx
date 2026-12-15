import { useEffect, useState } from "react";
import ModelIO from "./ModelIO";
import ToolIO from "./ToolIO";
import type { FlowSpan, MessageFlowStep } from "./messageFlowSteps";
import styles from "./stepDetails.module.less";

const noSpans: FlowSpan[] = [];

function modelSummary(span: FlowSpan) {
  const values = [
    typeof span.input_tokens === "number"
      ? `输入 ${span.input_tokens} Tokens`
      : undefined,
    typeof span.output_tokens === "number"
      ? `输出 ${span.output_tokens} Tokens`
      : undefined,
  ].filter(Boolean);
  return values.length
    ? [
        {
          label: String(span.model_key || span.name || "模型调用"),
          value: values.join(" · "),
        },
      ]
    : [];
}

export default function StepDetails({
  step,
  runId,
  sourceKey,
  active,
  refreshKey,
}: {
  step: MessageFlowStep;
  runId: string;
  sourceKey: string;
  active: boolean;
  refreshKey: number;
}) {
  const requestSpans = step.kind === "model" ? step.detailSpans : noSpans;
  const modelSpans = requestSpans.length
    ? requestSpans
    : step.primarySpan
    ? [step.primarySpan]
    : [];
  const latestSpan = modelSpans[modelSpans.length - 1] || step.primarySpan;
  const [selectedSpanId, setSelectedSpanId] = useState(
    latestSpan?.span_id || "",
  );
  const selectedSpan =
    requestSpans.find((span) => span.span_id === selectedSpanId) || latestSpan;

  useEffect(() => {
    if (!requestSpans.some((span) => span.span_id === selectedSpanId)) {
      setSelectedSpanId(latestSpan?.span_id || "");
    }
  }, [latestSpan?.span_id, requestSpans, selectedSpanId]);

  if (!selectedSpan) {
    return <div className={styles.empty}>步骤正文未记录</div>;
  }

  if (step.kind === "model") {
    return (
      <div className={styles.details}>
        {modelSpans.length > 1 && (
          <label className={styles.attemptPicker}>
            模型请求
            <select
              aria-label="模型请求轮次"
              value={selectedSpan.span_id}
              onChange={(event) => setSelectedSpanId(event.target.value)}
            >
              {modelSpans.map((span, index) => (
                <option key={span.span_id} value={span.span_id}>
                  第 {index + 1} 次 ·{" "}
                  {String(span.name || span.model_key || "模型调用")}
                </option>
              ))}
            </select>
          </label>
        )}
        {modelSpans.map((span) => {
          const detailScope = `${sourceKey}:${span.attempt_id || ""}`;
          const selected = span.span_id === selectedSpan.span_id;
          return (
            <div key={span.span_id} hidden={!selected}>
              <ModelIO
                key={`${detailScope}:${step.key}:${span.span_id}`}
                runId={runId}
                spanId={span.span_id}
                sourceKey={detailScope}
                summary={modelSummary(span)}
                active={active && selected}
                refreshKey={refreshKey}
                structured
                showBothDirections
              />
            </div>
          );
        })}
      </div>
    );
  }

  if (step.kind === "tool") {
    const detailScope = `${sourceKey}:${selectedSpan.attempt_id || ""}`;
    return (
      <div className={styles.details}>
        <ToolIO
          key={`${detailScope}:${step.key}:${selectedSpan.span_id}`}
          runId={runId}
          spanId={selectedSpan.span_id}
          sourceKey={detailScope}
          summary={[
            {
              label: "工具",
              value: String(
                selectedSpan.tool_key || selectedSpan.name || "未知工具",
              ),
            },
          ]}
          active={active}
          refreshKey={refreshKey}
          structured
          showBothDirections
        />
      </div>
    );
  }

  return <div className={styles.empty}>此步骤没有可查看的输入输出</div>;
}
