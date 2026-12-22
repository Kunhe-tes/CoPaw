import { afterEach, beforeEach, expect, it, vi } from "vitest";
import * as api from "./api";
import {
  fetchDistributeBranches,
  fetchDistributeTargets,
} from "./distributeTargets";
import { useIframeStore } from "../../stores/iframeStore";

const auth = vi.hoisted(() => ({
  external: false,
  token: "initial",
  refresh: vi.fn(),
}));
vi.mock("../../api/authHeaders", () => ({
  buildAuthHeaders: () => ({
    "X-Source-Id": "RCZT",
    "X-Auth-Authorization": `Bearer ${auth.token}`,
  }),
}));
vi.mock("../../api/externalToken", () => ({
  isExternalTokenEnabled: () => auth.external,
  ensureValidToken: auth.refresh,
  clearExternalToken: vi.fn(),
}));

let previousEnv: typeof window.__env__;
beforeEach(() => {
  previousEnv = window.__env__;
  window.__env__ = { baseUrl: "https://gateway.example" };
  auth.external = false;
  auth.token = "initial";
  auth.refresh.mockReset();
  useIframeStore.getState().clearContext();
  useIframeStore.getState().setContext({
    userId: "0001",
    userName: "张经理",
    bbk: "100",
    positionId: "RB0101",
  });
  vi.stubGlobal("fetch", vi.fn());
});
afterEach(() => {
  window.__env__ = previousEnv;
  vi.unstubAllGlobals();
});

it.each([
  [
    "/api/agent/workspace/skill-config/list",
    () => api.fetchScenesByCategory("finance"),
    [],
  ],
  [
    "/api/agent/workspace/skill-stats",
    () => api.fetchSkillStats(["p1"]),
    { items: [] },
  ],
  [
    "/api/agent/workspace/name-list",
    () => api.fetchNameList([{ skillId: "s1" }]),
    { list: [] },
  ],
] as const)(
  "%s 通过统一 request 拼接 baseUrl 和鉴权",
  async (path, call, data) => {
    vi.mocked(fetch).mockResolvedValueOnce(Response.json({ code: 200, data }));
    await call();
    const [url, options] = vi.mocked(fetch).mock.calls[0];
    expect(new URL(String(url)).origin).toBe("https://gateway.example");
    expect(new URL(String(url)).pathname).toBe(path);
    expect(new Headers(options?.headers).get("X-Source-Id")).toBe("RCZT");
    expect(new Headers(options?.headers).get("X-Auth-Authorization")).toBe(
      "Bearer initial",
    );
  },
);

it("移除客户按约定提交客户经理、客户和原因对象", async () => {
  vi.mocked(fetch).mockResolvedValueOnce(
    Response.json({ code: "200", data: true }),
  );
  await expect(
    api.removeCustomer({
      custUid: "CUST-001",
      custName: "赵雅琴",
      reasonType: "recently_contacted",
      reasonName: "近期联系过",
    }),
  ).resolves.toBe(true);
  const [url, options] = vi.mocked(fetch).mock.calls[0];
  expect(new URL(String(url)).pathname).toBe(
    "/api/agent/workspace/name-list/remove",
  );
  expect(options?.method).toBe("POST");
  expect(JSON.parse(String(options?.body))).toEqual({
    list: [
      {
        sapId: "0001",
        sapName: "张经理",
        bbkId: "100",
        custUid: "CUST-001",
        custName: "赵雅琴",
        reasonType: "recently_contacted",
        reasonName: "近期联系过",
      },
    ],
  });
});

it("移除客户业务失败时不返回成功", async () => {
  vi.mocked(fetch).mockResolvedValueOnce(
    Response.json({ code: "500", data: false }),
  );
  await expect(
    api.removeCustomer({
      custUid: "CUST-001",
      custName: "赵雅琴",
      reasonType: "other",
      reasonName: "其他",
    }),
  ).rejects.toThrow("客户移除接口返回失败：500");
});

it("规划通过统一 request 拼接 API base 和 /api 前缀", async () => {
  vi.mocked(fetch).mockResolvedValueOnce(
    Response.json({ code: 200, data: { items: [] } }),
  );
  await api.fetchPlanList(true);
  const [url, options] = vi.mocked(fetch).mock.calls[0];
  expect(String(url)).toMatch(
    /^https:\/\/gateway\.example\/api\/zt\/wealth\/plans\?/,
  );
  expect(new Headers(options?.headers).get("X-Source-Id")).toBe("RCZT");
});

it("规划 401 时复用统一 token 刷新和重试", async () => {
  auth.external = true;
  auth.refresh.mockImplementation(async () => {
    auth.token = "refreshed";
  });
  vi.mocked(fetch)
    .mockResolvedValueOnce(new Response(null, { status: 401 }))
    .mockResolvedValueOnce(Response.json({ code: 200, data: { items: [] } }));
  await expect(api.fetchPlanList(true)).resolves.toEqual([]);
  expect(auth.refresh).toHaveBeenCalledWith(true);
  expect(fetch).toHaveBeenCalledTimes(2);
  for (const [url] of vi.mocked(fetch).mock.calls) {
    expect(String(url)).toMatch(
      /^https:\/\/gateway\.example\/api\/zt\/wealth\/plans\?/,
    );
  }
  const retry = vi.mocked(fetch).mock.calls[1][1];
  expect(new Headers(retry?.headers).get("X-Auth-Authorization")).toBe(
    "Bearer refreshed",
  );
});

it("规划 200 HTML 响应仍按格式错误处理", async () => {
  vi.mocked(fetch).mockResolvedValueOnce(
    new Response("<html>SPA</html>", {
      headers: { "Content-Type": "text/html" },
    }),
  );
  await expect(api.fetchPlanList(true)).rejects.toThrow("规划接口响应格式错误");
});

it.each([
  ["/api/zt/wealth/wmadm/branchTreeInfo", fetchDistributeBranches],
  ["/api/zt/wealth/wmadm/getUserPostionByBrn", fetchDistributeTargets],
] as const)("分发 %s 通过统一 request 拼接路径和鉴权", async (path, call) => {
  useIframeStore
    .getState()
    .setContext({ sysId: "retail", orgCode: "100001", orgLvl: "70" });
  vi.mocked(fetch).mockResolvedValueOnce(
    Response.json({ code: "200", data: [] }),
  );
  await expect(call()).resolves.toEqual([]);
  const [url, options] = vi.mocked(fetch).mock.calls[0];
  expect(String(url)).toBe(`https://gateway.example${path}`);
  expect(new Headers(options?.headers).get("X-Source-Id")).toBe("RCZT");
  expect(options?.signal).toBeInstanceOf(AbortSignal);
});

it("查询姓名使用当前分行和运行时配置的 token，仅返回匹配 UID 的姓名", async () => {
  window.__env__ = { wealthLabelsToken: "labels-test" };
  useIframeStore.getState().setContext({ token: "current", userChange: true });
  const signal = new AbortController().signal;
  const fetchMock = vi.mocked(fetch);
  fetchMock.mockResolvedValueOnce(
    new Response(
      JSON.stringify({
        code: "0",
        data: [
          { custId: "other", G_BB1Q: "其他客户" },
          { custId: "u1", UID: "u1", G_BB1Q: "朱风" },
        ],
      }),
    ),
  );
  await expect(api.fetchCustomerName("u1", signal)).resolves.toBe("朱风");
  expect(fetchMock).toHaveBeenCalledWith(
    "/getLabels",
    expect.objectContaining({
      method: "POST",
      signal,
    }),
  );
  expect(JSON.parse(String(fetchMock.mock.calls[0][1]?.body))).toEqual({
    data: [{ custId: "u1", bbknbr: "100" }],
    token: "labels-test",
    custType: "uid",
    fields: [{ id: "G_BB1Q" }],
  });
  fetchMock.mockResolvedValueOnce(
    new Response(
      JSON.stringify({
        code: "0",
        data: [{ UID: "other", G_BB1Q: "其他客户" }],
      }),
    ),
  );
  await expect(api.fetchCustomerName("u1", signal)).resolves.toBeNull();
  fetchMock.mockResolvedValueOnce(
    new Response(
      JSON.stringify({ code: "403", data: [{ UID: "u1", G_BB1Q: "朱风" }] }),
    ),
  );
  await expect(api.fetchCustomerName("u1", signal)).rejects.toThrow();
});

it("查询姓名无需登录 token", async () => {
  window.__env__ = { wealthLabelsToken: "labels-test" };
  useIframeStore.getState().setContext({ token: null, userChange: true });
  vi.mocked(fetch).mockResolvedValueOnce(
    Response.json({ code: "0", data: [] }),
  );
  await expect(
    api.fetchCustomerName("u1", new AbortController().signal),
  ).resolves.toBeNull();
  expect(
    JSON.parse(String(vi.mocked(fetch).mock.calls[0][1]?.body)).token,
  ).toBe("labels-test");
});

it.each([undefined, "", "   "])(
  "配置 token 缺失或为空时不查询姓名 (%s)",
  async (wealthLabelsToken) => {
    window.__env__ = { wealthLabelsToken };
    await expect(
      api.fetchCustomerName("u1", new AbortController().signal),
    ).rejects.toThrow("未配置客户姓名查询 token");
    expect(fetch).not.toHaveBeenCalled();
  },
);

it("缺少分行时不查询姓名", async () => {
  window.__env__ = { wealthLabelsToken: "labels-test" };
  useIframeStore.getState().setContext({ bbk: null });
  await expect(
    api.fetchCustomerName("u1", new AbortController().signal),
  ).rejects.toThrow();
  expect(fetch).not.toHaveBeenCalled();
});
