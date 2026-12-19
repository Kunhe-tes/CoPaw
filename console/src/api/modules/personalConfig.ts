import { request } from "../request";
import type {
  PersonalAnswerClosurePreference,
  PersonalConfigResponse,
} from "../types/personalConfig";

export const personalConfigApi = {
  get(): Promise<PersonalConfigResponse> {
    return request<PersonalConfigResponse>("/agent/personal-config");
  },

  update(
    preference: PersonalAnswerClosurePreference,
  ): Promise<PersonalConfigResponse> {
    return request<PersonalConfigResponse>("/agent/personal-config", {
      method: "PUT",
      body: JSON.stringify({ answer_closure_assessment: preference }),
    });
  },
};
