import { request } from "../../api/request";

interface FirstBbkResponse {
  code: number | string;
  data?: string | null;
}

async function lookup(bbkOrgId: string): Promise<string | null> {
  const controller = new AbortController();
  let timer: ReturnType<typeof setTimeout>;
  const timeout = new Promise<null>((resolve) => {
    timer = setTimeout(() => {
      resolve(null);
      controller.abort();
    }, 2000);
  });
  try {
    const query = new URLSearchParams({ bbkOrgId });
    const response = await Promise.race([
      request<FirstBbkResponse>(`/agent/workspace/get-first-bbk?${query}`, {
        method: "POST",
        signal: controller.signal,
      }),
      timeout,
    ]);
    if (String(response?.code) !== "200") return null;
    return typeof response?.data === "string"
      ? response.data.trim() || null
      : null;
  } catch {
    return null;
  } finally {
    clearTimeout(timer!);
  }
}

// 仅保留当前登录范围，切换用户或机构后，旧响应不能覆盖新范围。
interface BranchScope {
  identity: string;
  firstBbkId: string | null;
  pending?: Promise<void>;
}
let current: BranchScope | undefined;

function isFirstBbkEnabled() {
  return window.__env__?.wealthFirstBbkEnabled === true;
}

export function getFirstBbkId(identity: string) {
  if (!isFirstBbkEnabled()) return null;
  return current?.identity === identity ? current.firstBbkId : null;
}

export function initializeFirstBbk(identity: string, bbk: string | null) {
  if (!isFirstBbkEnabled()) {
    current = undefined;
    return;
  }
  if (current?.identity === identity && (current.firstBbkId || current.pending))
    return current.pending;

  const scope: BranchScope = { identity, firstBbkId: null };
  current = scope;
  const orgId = bbk?.trim();
  if (!orgId) return;
  scope.pending = lookup(orgId).then((value) => {
    scope.firstBbkId = value;
    scope.pending = undefined;
  });
  return scope.pending;
}
