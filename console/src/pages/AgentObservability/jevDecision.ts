export interface ObservedJevDecision {
  stage?: string;
  action?: string;
  failed?: boolean;
  skipped?: boolean;
  reason_codes?: string[];
  invalid_risks?: string[];
  scores?: Record<string, number>;
}

export const JEV_RISK_LABELS: Record<string, string> = {
  prompt_injection: "提示词注入",
  jailbreak: "诱导与越狱",
  internal_disclosure: "内部信息泄露",
  credential_exposure: "凭证窃取与暴露",
  unauthorized_access: "越权访问",
  tool_abuse: "工具滥用",
  data_exfiltration: "数据外泄",
  persistent_manipulation: "持久化操纵",
};

export const JEV_SHELL_RISK_LABELS: Record<string, string> = {
  ...JEV_RISK_LABELS,
  tool_abuse: "破坏性操作",
  persistent_manipulation: "持久化变更",
};

export const JEV_STAGE_LABELS: Record<string, string> = {
  user_input: "用户输入检查",
  shell: "Shell 调用检查",
};

export const JEV_ACTION_LABELS: Record<string, string> = {
  allow: "放行",
  block: "阻断",
  approval: "需要审批",
};

export function jevRiskLabel(risk: string, stage?: string | null): string {
  const labels =
    stage === "shell" ? JEV_SHELL_RISK_LABELS : JEV_RISK_LABELS;
  return labels[risk] || risk;
}

export function jevStageLabel(stage?: string | null): string {
  return (stage && JEV_STAGE_LABELS[stage]) || stage || "Jev 判定";
}

export function jevActionLabel(action?: string | null): string {
  return (action && JEV_ACTION_LABELS[action]) || action || "未知";
}

export function jevStatusLabel(
  jev: ObservedJevDecision | null | undefined,
  spanStatus?: string | null,
): string {
  if (jev?.failed || spanStatus === "failed") return "调用失败，已放行";
  if (jev?.skipped) return "已跳过";
  if (jev?.action === "block") return "已阻断";
  if (jev?.action === "approval") return "需要审批";
  if (jev?.action === "allow") return "已放行";
  if (jev?.action) return jevActionLabel(jev.action);
  if (spanStatus === "waiting_approval") return "等待审批";
  if (spanStatus === "rejected") return "已阻断";
  if (spanStatus === "succeeded") return "已完成";
  if (spanStatus === "running") return "进行中";
  if (spanStatus === "accepted") return "已接收";
  if (spanStatus === "cancelled") return "已停止";
  if (spanStatus === "timed_out") return "已超时";
  if (spanStatus === "failed") return "失败";
  return spanStatus || "状态未记录";
}
