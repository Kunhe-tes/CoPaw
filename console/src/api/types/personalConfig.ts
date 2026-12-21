export type PersonalAnswerClosurePreference = "inherit" | "on" | "off";

export interface PersonalAnswerClosureAssessment {
  preference: PersonalAnswerClosurePreference;
  source_default: boolean;
  effective: boolean;
}

export interface PersonalConfigResponse {
  answer_closure_assessment: PersonalAnswerClosureAssessment;
}

export interface PersonalConfigUpdateRequest {
  answer_closure_assessment: PersonalAnswerClosurePreference;
}
