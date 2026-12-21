import { request } from "../request";
import type {
  PersonalAnswerClosurePreference,
  PersonalConfigResponse,
} from "../types/personalConfig";

export interface PersonalConfigRequestIdentity {
  userId: string;
  sourceId: string;
}

function identityHeaders(identity: PersonalConfigRequestIdentity) {
  return {
    "X-User-Id": identity.userId,
    "X-Tenant-Id": identity.userId,
    "X-Source-Id": identity.sourceId,
    "X-Scope-Id": `${identity.userId}-${identity.sourceId}`,
  };
}

export const personalConfigApi = {
  get(
    identity: PersonalConfigRequestIdentity,
  ): Promise<PersonalConfigResponse> {
    return request<PersonalConfigResponse>("/agent/personal-config", {
      headers: identityHeaders(identity),
    });
  },

  update(
    preference: PersonalAnswerClosurePreference,
    identity: PersonalConfigRequestIdentity,
  ): Promise<PersonalConfigResponse> {
    return request<PersonalConfigResponse>("/agent/personal-config", {
      method: "PUT",
      headers: identityHeaders(identity),
      body: JSON.stringify({ answer_closure_assessment: preference }),
    });
  },
};
