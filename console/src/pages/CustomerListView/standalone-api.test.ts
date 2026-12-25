import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { fetchNameList } from "../WealthWorkbench/api";
import { request } from "@/api/request";
import { useIframeStore } from "@/stores/iframeStore";
import { useWealthStore } from "../WealthWorkbench/store";

vi.mock("@/api/request", () => ({ request: vi.fn() }));
vi.mock("@/utils/identity", () => ({ getUserId: () => "10086" }));

afterEach(() => vi.unstubAllGlobals());

beforeEach(() => {
  vi.stubGlobal("__env__", { wealthFirstBbkEnabled: true });
  useWealthStore.setState(useWealthStore.getInitialState(), true);
  vi.mocked(request).mockReset();
  vi.mocked(request).mockResolvedValue({ code: 200, data: { list: [] } });
  window.history.replaceState({}, "", "/customerListView");
  useIframeStore.setState({
    userId: "10086",
    bbk: "755",
    orgCode: "0755001",
    positionId: "RB0101",
    pageSource: null,
    platformSource: null,
  });
});

it("独立名单请求读取 URL 来源并省略岗位和支行", async () => {
  window.history.replaceState(
    {},
    "",
    "/customerListView?pageSource=RM&platformSource=SKILL_CONFIG",
  );

  await fetchNameList([{ skillId: "skill-1" }], "10086", 2, {
    standalone: true,
  });

  const body = JSON.parse(String(vi.mocked(request).mock.calls[0][1]?.body));
  expect(body).toEqual({
    skillIds: [{ skillId: "skill-1" }],
    bbkId: "755",
    sapId: "10086",
    pageSource: "RM",
    platformSource: "SKILL_CONFIG",
    touched: 2,
  });
});

it("独立名单请求优先读取 iframe 来源", async () => {
  window.history.replaceState(
    {},
    "",
    "/customerListView?pageSource=URL_PAGE&platformSource=URL_PLATFORM",
  );
  useIframeStore.setState({
    pageSource: "IFRAME_PAGE",
    platformSource: "IFRAME_PLATFORM",
  });

  await fetchNameList([{ skillId: "skill-1" }], "10086", 2, {
    standalone: true,
  });

  const body = JSON.parse(String(vi.mocked(request).mock.calls[0][1]?.body));
  expect(body.pageSource).toBe("IFRAME_PAGE");
  expect(body.platformSource).toBe("IFRAME_PLATFORM");
});

it("独立页面无岗位参数时首次加载和刷新规划均使用客户经理角色", async () => {
  useIframeStore.getState().setContext({ positionId: null });
  vi.mocked(request)
    .mockResolvedValueOnce({ code: "200", data: "001" })
    .mockResolvedValue({ code: 200, data: { items: [] } });

  await useWealthStore.getState().init({ role: "rm", standaloneTasks: true });
  await useWealthStore.getState().refreshPlans(true);

  expect(request).toHaveBeenNthCalledWith(
    1,
    "/agent/workspace/get-first-bbk?bbkOrgId=755",
    expect.objectContaining({ method: "POST" }),
  );
  const planUrls = vi
    .mocked(request)
    .mock.calls.slice(1)
    .map(([path]) => new URL(path, "https://example.test"));
  expect(planUrls).toHaveLength(2);
  for (const url of planUrls) {
    expect(Object.fromEntries(url.searchParams)).toEqual({
      sapId: "10086",
      role: "rm",
      bbkId: "001",
    });
  }
});
