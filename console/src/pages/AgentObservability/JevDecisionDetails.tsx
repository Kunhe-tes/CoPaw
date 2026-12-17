import {
  jevActionLabel,
  jevRiskLabel,
  jevStageLabel,
  jevStatusLabel,
  type ObservedJevDecision,
} from "./jevDecision";

export default function JevDecisionDetails(props: {
  jev?: ObservedJevDecision | null;
}) {
  const jev = props.jev;
  if (!jev) {
    return <div>Jev 判定数据未记录</div>;
  }
  const scores = Object.entries(jev.scores || {});
  return (
    <>
      <div>
        {jevStageLabel(jev.stage)} · {jevStatusLabel(jev)}
      </div>
      <div>处置：{jevActionLabel(jev.action)}</div>
      {jev.reason_codes && jev.reason_codes.length > 0 && (
        <div>
          命中风险：
          {jev.reason_codes
            .map((risk) => jevRiskLabel(risk, jev.stage))
            .join("、")}
        </div>
      )}
      {jev.invalid_risks && jev.invalid_risks.length > 0 && (
        <div>
          无效评分项：
          {jev.invalid_risks
            .map((risk) => jevRiskLabel(risk, jev.stage))
            .join("、")}
        </div>
      )}
      {scores.length > 0 && (
        <div>
          风险评分：
          {scores.map(([risk, score], index) => (
            <span key={risk}>
              {jevRiskLabel(risk, jev.stage)} {score.toFixed(4)}
              {index === scores.length - 1 ? "" : "；"}
            </span>
          ))}
        </div>
      )}
    </>
  );
}
