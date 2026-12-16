import {
  jevActionLabel,
  jevRiskLabel,
  jevStageLabel,
  jevStatusLabel,
  type ObservedJevDecision,
} from "./jevDecision";

export default function JevDecisionDetails(props: {
  jev: ObservedJevDecision;
}) {
  const { jev } = props;
  const scores = Object.entries(jev.scores || {});
  return (
    <>
      <div>
        {jevStageLabel(jev.stage)} · {jevStatusLabel(jev)}
        {jev.skipped ? " · 已跳过" : ""}
        {jev.failed ? " · 判定调用失败" : ""}
      </div>
      <div>处置：{jevActionLabel(jev.action)}</div>
      {jev.reason_codes && jev.reason_codes.length > 0 && (
        <div>
          命中风险：
          {jev.reason_codes.map(jevRiskLabel).join("、")}
        </div>
      )}
      {jev.invalid_risks && jev.invalid_risks.length > 0 && (
        <div>
          无效评分项：
          {jev.invalid_risks.map(jevRiskLabel).join("、")}
        </div>
      )}
      {scores.length > 0 && (
        <div>
          风险评分：
          {scores.map(([risk, score]) => (
            <span key={risk}>
              {jevRiskLabel(risk)} {score.toFixed(4)}
              {risk === scores[scores.length - 1][0] ? "" : "；"}
            </span>
          ))}
        </div>
      )}
    </>
  );
}
