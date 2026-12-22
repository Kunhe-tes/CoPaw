import type {
  PersonalAnswerClosureAssessment,
  PersonalAnswerClosurePreference,
} from "@/api/types/personalConfig";

const labels: Record<PersonalAnswerClosurePreference, string> = {
  inherit: "继承系统设置",
  on: "开启",
  off: "关闭",
};

export function getPersonalAnswerClosureSummary(
  assessment: PersonalAnswerClosureAssessment | null,
  loading: boolean,
): string {
  if (loading && !assessment) return "正在加载个人设置";
  if (!assessment) return "个人设置暂不可用";
  const sourceDefault = assessment.source_default ? "开启" : "关闭";
  const effective = assessment.effective ? "开启" : "关闭";
  return `个人选择：${
    labels[assessment.preference]
  } · 来源默认：${sourceDefault} · 当前生效：${effective}`;
}
