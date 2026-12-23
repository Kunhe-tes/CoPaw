import { request } from "../../api/request";

interface FirstBbkResponse {
  code: number | string;
  data?: string | null;
}

// 只在当前页面生命周期内共享查询。单次规划请求取消时不影响其他等待者。
const byUserAndOrg = new Map<string, Promise<string | null>>();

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

export function temporaryPlanBbk(
  sapId: string,
  bbkOrgId: string,
): Promise<string | null> {
  const orgId = bbkOrgId.trim();
  if (!orgId) return Promise.resolve(null);
  const key = JSON.stringify([sapId, orgId]);
  const cached = byUserAndOrg.get(key);
  if (cached) return cached;
  const pending = lookup(orgId).then((bbkId) => {
    if (!bbkId) byUserAndOrg.delete(key);
    return bbkId;
  });
  byUserAndOrg.set(key, pending);
  return pending;
}
