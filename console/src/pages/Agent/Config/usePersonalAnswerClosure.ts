import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
} from "react";
import { personalConfigApi } from "@/api/modules/personalConfig";
import type {
  PersonalAnswerClosureAssessment,
  PersonalAnswerClosurePreference,
} from "@/api/types/personalConfig";
import { DEFAULT_SOURCE_ID } from "@/constants/identity";
import { useIframeStore } from "@/stores/iframeStore";
import { getUserId, subscribeCurrentUserId } from "@/utils/identity";

interface ScopedAssessment {
  scopeKey: string;
  value: PersonalAnswerClosureAssessment;
}

function errorMessage(error: unknown, fallback: string): string {
  if (
    error &&
    typeof error === "object" &&
    "status" in error &&
    (error.status === 401 || error.status === 403)
  ) {
    return "当前身份无权访问个人设置";
  }
  return error instanceof Error ? error.message : fallback;
}

export function usePersonalAnswerClosure() {
  const iframeUserId = useIframeStore((state) => state.userId);
  const iframeSourceId = useIframeStore((state) => state.source);
  const fallbackUserId = useSyncExternalStore(
    subscribeCurrentUserId,
    getUserId,
    getUserId,
  );
  // Match buildAuthHeaders: tenant and user both come from getUserId(), while
  // source falls back to DEFAULT_SOURCE_ID when the iframe omits it.
  const userId = iframeUserId || fallbackUserId;
  const tenantId = userId;
  const sourceId = iframeSourceId || DEFAULT_SOURCE_ID;
  const identity = useMemo(() => ({ userId, sourceId }), [userId, sourceId]);
  const scopeKey = JSON.stringify([sourceId, tenantId, userId]);
  const currentScope = useRef(scopeKey);
  currentScope.current = scopeKey;
  const requestSequence = useRef(0);
  const [assessmentState, setAssessmentState] =
    useState<ScopedAssessment | null>(null);
  const [selectionState, setSelectionState] = useState<{
    scopeKey: string;
    value: PersonalAnswerClosurePreference;
  } | null>(null);
  const [loadingState, setLoadingState] = useState<{
    scopeKey: string;
    value: boolean;
  } | null>(null);
  const [savingState, setSavingState] = useState<{
    scopeKey: string;
    value: boolean;
  } | null>(null);
  const [errorState, setErrorState] = useState<{
    scopeKey: string;
    value: string | null;
  } | null>(null);

  const load = useCallback(async () => {
    const scope = scopeKey;
    const sequence = ++requestSequence.current;
    setLoadingState({ scopeKey: scope, value: true });
    setErrorState({ scopeKey: scope, value: null });
    try {
      const response = await personalConfigApi.get(identity);
      if (
        currentScope.current !== scope ||
        requestSequence.current !== sequence
      )
        return;
      setAssessmentState({
        scopeKey: scope,
        value: response.answer_closure_assessment,
      });
      setSelectionState({
        scopeKey: scope,
        value: response.answer_closure_assessment.preference,
      });
    } catch (error) {
      if (
        currentScope.current !== scope ||
        requestSequence.current !== sequence
      )
        return;
      setErrorState({
        scopeKey: scope,
        value: errorMessage(error, "加载个人设置失败"),
      });
    } finally {
      if (
        currentScope.current === scope &&
        requestSequence.current === sequence
      ) {
        setLoadingState({ scopeKey: scope, value: false });
      }
    }
  }, [identity, scopeKey]);

  useEffect(() => {
    void load();
    return () => {
      requestSequence.current += 1;
    };
  }, [load]);

  const save = useCallback(async () => {
    const scope = scopeKey;
    const preference =
      selectionState?.scopeKey === scope ? selectionState.value : "inherit";
    const sequence = ++requestSequence.current;
    setSavingState({ scopeKey: scope, value: true });
    setErrorState({ scopeKey: scope, value: null });
    try {
      const response = await personalConfigApi.update(preference, identity);
      if (
        currentScope.current !== scope ||
        requestSequence.current !== sequence
      )
        return;
      setAssessmentState({
        scopeKey: scope,
        value: response.answer_closure_assessment,
      });
      setSelectionState({
        scopeKey: scope,
        value: response.answer_closure_assessment.preference,
      });
    } catch (error) {
      if (
        currentScope.current !== scope ||
        requestSequence.current !== sequence
      )
        return;
      setErrorState({
        scopeKey: scope,
        value: errorMessage(error, "保存个人设置失败"),
      });
    } finally {
      if (
        currentScope.current === scope &&
        requestSequence.current === sequence
      ) {
        setSavingState({ scopeKey: scope, value: false });
      }
    }
  }, [identity, scopeKey, selectionState]);

  const setPreference = useCallback(
    (value: PersonalAnswerClosurePreference) =>
      setSelectionState({ scopeKey, value }),
    [scopeKey],
  );

  return {
    assessment:
      assessmentState?.scopeKey === scopeKey ? assessmentState.value : null,
    preference:
      selectionState?.scopeKey === scopeKey ? selectionState.value : "inherit",
    setPreference,
    loading: loadingState?.scopeKey === scopeKey ? loadingState.value : true,
    saving: savingState?.scopeKey === scopeKey ? savingState.value : false,
    error: errorState?.scopeKey === scopeKey ? errorState.value : null,
    load,
    save,
  };
}
