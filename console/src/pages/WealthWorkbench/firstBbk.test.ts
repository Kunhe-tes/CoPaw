import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { request } from "@/api/request";
import { useIframeStore } from "@/stores/iframeStore";
import { useWealthStore } from "./store";
import { fetchInsuranceTracking } from "./Tasks/InsuranceTracking/api";
import { getWorkbenchContext } from "./operations";
import {
  fetchNameList,
  fetchPlanList,
  fetchSceneSkills,
  removeCustomer,
} from "./api";

vi.mock("@/api/request", () => ({ request: vi.fn() }));
const send = vi.mocked(request);
const original = "A+B&3";
const path = "/agent/workspace/get-first-bbk?bbkOrgId=A%2BB%263";

beforeEach(() => {
  vi.stubGlobal("__env__", { wealthFirstBbkEnabled: true });
  send.mockReset().mockResolvedValue({ code: "200", data: { items: [] } });
  useWealthStore.setState(useWealthStore.getInitialState(), true);
  useIframeStore.getState().setContext({
    userId: expect.getState().currentTestName,
    positionId: "RB0101",
    bbk: original,
    orgCode: "outlet",
  });
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
  useIframeStore.getState().clearContext();
});

it("初始化复用并发查询，规划刷新、场景和移除使用一级分行，名单和登录上下文保留原值", async () => {
  send.mockResolvedValueOnce({ code: "200", data: "001" });
  const init = useWealthStore.getState().init;
  const pending = Promise.all([init(), init()]);
  expect(send).toHaveBeenCalledTimes(1);
  expect(send.mock.calls[0][0]).toBe(path);
  expect(send.mock.calls[0][1]?.method).toBe("POST");
  expect(send.mock.calls[0][1]?.body).toBeUndefined();
  expect(useWealthStore.getState().initialized).toBe(false);
  await pending;
  await init();
  await useWealthStore.getState().refreshPlans(true);
  expect(send).toHaveBeenCalledTimes(3);
  for (const [url] of send.mock.calls.slice(1))
    expect(url).toContain("bbkId=001");
  expect(useIframeStore.getState().bbk).toBe(original);
  expect(getWorkbenchContext()).toMatchObject({
    bbk: "001",
    orgCode: "outlet",
  });
  send
    .mockResolvedValueOnce({ code: 200, data: [] })
    .mockResolvedValueOnce({ code: 200, data: { list: [] } })
    .mockResolvedValueOnce({ code: 200, data: true });
  await fetchSceneSkills("finance");
  await fetchNameList([{ skillId: "1" }]);
  await removeCustomer({
    custUid: "1",
    custName: "客户",
    reasonType: "other",
    reasonName: "其他",
  });
  send.mockResolvedValueOnce({ code: 200, data: [] });
  await fetchInsuranceTracking();
  const bodies = send.mock.calls
    .slice(3)
    .map(([, options]) => JSON.parse(String(options?.body)));
  expect(bodies[0].bbkId).toBe("001");
  expect(bodies[1].bbkId).toBe(original);
  expect(bodies[2].list[0].bbkId).toBe("001");
  expect(bodies[3].items[0].bbkId).toBe("001");
});

it("直接查规划不再触发分行换算", async () => {
  await fetchPlanList(true);
  expect(send).toHaveBeenCalledTimes(1);
  expect(send.mock.calls[0][0]).toMatch(/^\/zt\/wealth\/plans\?/);
});

it.each(["业务失败", "空值", "网络失败", "超时"])(
  "%s 时继续以原分行加载规划",
  async (kind) => {
    vi.useFakeTimers();
    if (kind === "超时")
      send.mockImplementationOnce(() => new Promise(() => {}));
    else if (kind === "网络失败")
      send.mockRejectedValueOnce(new Error("offline"));
    else
      send.mockResolvedValueOnce(
        kind === "空值"
          ? { code: "200", data: " " }
          : { code: 500, data: "001" },
      );
    const pending = useWealthStore.getState().init();
    await vi.advanceTimersByTimeAsync(2000);
    expect(send).toHaveBeenCalledTimes(2);
    await vi.runAllTimersAsync();
    await pending;
    expect(send.mock.calls[1][0]).toContain("bbkId=A%2BB%263");
    expect(useWealthStore.getState().plansLoaded).toBe(true);
  },
);

it("切换机构后旧响应不能覆盖新分行或继续发起旧规划请求", async () => {
  let finish!: (value: unknown) => void;
  send
    .mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          finish = resolve;
        }),
    )
    .mockResolvedValueOnce({ code: 200, data: "002" });
  const first = useWealthStore.getState().init();
  useIframeStore.getState().setContext({ bbk: "branch-b" });
  await useWealthStore.getState().init();
  finish({ code: 200, data: "001" });
  await first;
  expect(send).toHaveBeenCalledTimes(3);
  expect(send.mock.calls[2][0]).toContain("bbkId=002");
  expect(getWorkbenchContext().bbk).toBe("002");
});

it("没有原分行时不发送空参数，身份补齐后重新初始化", async () => {
  useIframeStore.getState().setContext({ bbk: null });
  await useWealthStore.getState().init();
  expect(send.mock.calls[0][0]).toMatch(/^\/zt\/wealth\/plans\?/);
  useIframeStore.getState().setContext({ bbk: original });
  send.mockResolvedValueOnce({ code: 200, data: "001" });
  await useWealthStore.getState().init();
  expect(send.mock.calls[1][0]).toBe(path);
  expect(send.mock.calls[2][0]).toContain("bbkId=001");
});

it.each([
  ["关闭", { wealthFirstBbkEnabled: false }],
  ["未配置", {}],
  ["缺少运行时配置", undefined],
  ["字符串 true", { wealthFirstBbkEnabled: "true" }],
])("开关%s时跳过换算，立即按原分行查询规划", async (_, env) => {
  vi.stubGlobal("__env__", env);
  const pending = useWealthStore.getState().init();
  expect(useWealthStore.getState().initialized).toBe(true);
  expect(send).toHaveBeenCalledTimes(1);
  expect(send.mock.calls[0][0]).toMatch(
    /^\/zt\/wealth\/plans\?.*bbkId=A%2BB%263/,
  );
  await pending;
  expect(send).toHaveBeenCalledTimes(1);
  expect(getWorkbenchContext().bbk).toBe(original);
});

it("关闭开关后不再使用已缓存的一级分行号", async () => {
  send.mockResolvedValueOnce({ code: "200", data: "001" });
  await useWealthStore.getState().init();
  expect(getWorkbenchContext().bbk).toBe("001");
  vi.stubGlobal("__env__", { wealthFirstBbkEnabled: false });
  expect(getWorkbenchContext().bbk).toBe(original);
  await fetchPlanList(true);
  expect(send.mock.calls[2][0]).toContain("bbkId=A%2BB%263");
});
