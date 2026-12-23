import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as api from "./api";
import { request } from "../../api/request";
import { useIframeStore } from "../../stores/iframeStore";
import { useAgentStore } from "../../stores/agentStore";
import { taskCategoryIcon } from "./mock/data";
import { buildTaskTree, planItemScheduledOn, scheduleLabel } from "./utils";
import type { Account, Draft } from "./types";

vi.mock("../../api/request", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../../api/request")>();
  return { ...actual, request: vi.fn(actual.request) };
});
vi.mock("../../api/config", () => ({
  getApiUrl: (path: string) => `/api${path}`,
  getApiToken: () => "",
  clearAuthToken: vi.fn(),
}));
vi.mock("../../api/externalToken", () => ({
  isExternalTokenEnabled: () => false,
  clearExternalToken: vi.fn(),
}));

vi.mock("../../api/authHeaders", () => ({
  buildAuthHeaders: () => ({ "X-Source-Id": "RCZT", "X-User-Id": "000123" }),
}));

const account: Account = {
  id: "president",
  name: "行长",
  role: "支行行长",
  department: "支行",
  source: "行长关注",
};
const draft: Draft = {
  name: "  经营规划  ",
  items: [
    {
      id: "skill-a",
      sceneName: "经营场景",
      categoryCode: "finance",
      categoryLabel: "理财",
      itemId: "item-a",
      direction: "方向",
      cycle: "自定义",
      start: "2026-10-19",
      end: "2026-10-31",
      cronExample: "生成名单",
      mcpRelations: ["mcp-a"],
      schedule: { type: "daily", hour: 9, minute: 0 },
    },
  ],
};
const view = {
  id: "plan-a",
  name: "经营规划",
  sourceLabel: "行长关注",
  periodStart: "2026-10-19",
  periodEnd: "2026-10-31",
  publishStatus: "published",
  boardStatus: "分发中",
  editable: true,
  scenes: [
    {
      sceneId: "skill-a",
      sceneName: "经营场景",
      category: "finance",
      categoryLabel: "理财",
      itemId: "item-a",
      cronExpr: "0 9 * * *",
      cronExample: "生成名单",
      mcpRelations: ["mcp-a"],
      startDate: "2026-10-19",
      endDate: "2026-10-31",
    },
  ],
  targets: [
    {
      sapId: "0001",
      name: "客户经理",
      bbkId: "recipient-bank",
      bbkOrgId: "recipient-org",
    },
  ],
};
const ok = (data: unknown) =>
  jsonResponse(JSON.stringify({ code: "200", message: "ok", data }));

beforeEach(() => {
  vi.mocked(request).mockClear();
  vi.stubGlobal("fetch", vi.fn());
  useIframeStore.getState().clearContext();
  useIframeStore.getState().setContext({
    userId: "000123",
    positionId: "RB1101",
    bbk: "branch-a",
    orgCode: "org-a",
    userName: "真实姓名",
    source: "RMASSIST",
  });
  useAgentStore.getState().setSelectedAgent("agent-a");
  document.cookie = "token=gateway-token; path=/";
});
afterEach(() => {
  vi.unstubAllGlobals();
  useAgentStore.getState().setSelectedAgent("default");
  document.cookie = "token=; Max-Age=0; path=/";
});

describe("Java 规划网关契约", () => {
  it.each([
    ["customer_segment", undefined, "客群", "users"],
    ["personal_loan", null, "个贷", "bank"],
    ["asset_allocation", "  ", "资配", "pie"],
    ["loan", "分行贷款", "贷款", "bank"],
    ["personal_loan", "保险", "个贷", "bank"],
    ["asset_allocation", "asset_allocation", "资配", "pie"],
    ["unknown", "分行特色", "分行特色", "layer"],
    ["unknown", "", "其他", "layer"],
    ["finance", "", "理财", "money"],
    ["payroll", "", "代发", "user"],
  ] as const)(
    "今日任务按规划分类 %s 分组并显示图标",
    async (category, categoryLabel, label, icon) => {
      const scenes = [{ ...view.scenes[0], category, categoryLabel }];
      vi.mocked(fetch).mockResolvedValueOnce(
        ok({ items: [{ ...view, scenes }] }),
      );
      const tree = buildTaskTree(await api.fetchPlanList(true), "2026-10-19");
      expect(tree.map((group) => group.category)).toEqual([label]);
      expect(taskCategoryIcon(tree[0].category)).toBe(icon);
    },
  );

  it("工作日发布后按周一至周五回显与展示日历", async () => {
    const cronExpr = "0 8 * * mon-fri";
    vi.mocked(fetch)
      .mockResolvedValueOnce(ok({ id: "plan-a" }))
      .mockResolvedValueOnce(
        ok({ items: [{ ...view, scenes: [{ ...view.scenes[0], cronExpr }] }] }),
      );
    const {
      plans: [plan],
    } = await api.publishPlan(
      account,
      {
        ...draft,
        items: [{ ...draft.items[0], schedule: { type: "weekdays" } }],
      },
      null,
      [],
    );
    const body = JSON.parse(String(vi.mocked(fetch).mock.calls[0][1]?.body));
    expect(body.scenes[0].cronExpr).toBe(cronExpr);
    const [item] = plan.items;
    expect(scheduleLabel(item.schedule)).toBe("工作日 08:00");
    expect(planItemScheduledOn(plan, item, "2026-10-23")).toBe(true);
    expect(planItemScheduledOn(plan, item, "2026-10-24")).toBe(false);
    expect(planItemScheduledOn(plan, item, "2026-10-25")).toBe(false);
    expect(planItemScheduledOn(plan, item, "2026-10-26")).toBe(true);
  });

  it("工作台展示开关随规划提交，缺省回显为开启", async () => {
    vi.mocked(fetch)
      .mockResolvedValueOnce(ok({ id: "plan-a" }))
      .mockResolvedValueOnce(ok({ items: [view] }));
    const { plans } = await api.publishPlan(
      account,
      {
        ...draft,
        items: [{ ...draft.items[0], showInWorkbench: false }],
      },
      null,
      [],
    );
    const body = JSON.parse(String(vi.mocked(fetch).mock.calls[0][1]?.body));
    expect(body.scenes[0].unShow).toBe(1);
    expect(body.scenes[0]).not.toHaveProperty("showInWorkbench");
    expect(plans[0].items![0].showInWorkbench).toBe(true);

    vi.mocked(fetch).mockResolvedValueOnce(
      ok({ items: [{ ...view, scenes: [{ ...view.scenes[0], unShow: 1 }] }] }),
    );
    const hiddenPlans = await api.fetchPlanList(true);
    expect(hiddenPlans[0].items![0].showInWorkbench).toBe(false);
  });

  it.each(["daily", "weekly"] as const)(
    "%s 名单推送未设置时间时提交08:00，督办仍为17:00",
    async (type) => {
      vi.mocked(fetch)
        .mockResolvedValueOnce(ok({ id: "plan-a" }))
        .mockResolvedValueOnce(ok({ items: [view] }));
      await api.publishPlan(
        account,
        {
          ...draft,
          items: [{ ...draft.items[0], schedule: { type } }],
        },
        null,
        [],
      );
      const body = JSON.parse(String(vi.mocked(fetch).mock.calls[0][1]?.body));
      expect(body.scenes[0]).toMatchObject({
        cronExpr: type === "daily" ? "0 8 * * *" : "0 8 * * mon",
        monitorTimeCron: "0 17 * * *",
      });
    },
  );

  it.each([
    [null, "RCZT"],
    ["plan-a", "RCZT"],
    [null, "NEW_CHANNEL"],
    ["plan-a", "NEW_CHANNEL"],
  ] as const)(
    "创建/更新规划 %s 时保留消息渠道 %s",
    async (editingId, source) => {
      useIframeStore.getState().setContext({ source });
      vi.mocked(fetch)
        .mockResolvedValueOnce(
          ok({ id: "plan-a", publishStatus: "publishing" }),
        )
        .mockResolvedValueOnce(ok({ items: [view] }));
      await api.publishPlan(account, draft, editingId, []);
      expect(
        JSON.parse(String(vi.mocked(fetch).mock.calls[0][1]?.body)),
      ).toMatchObject({ sourceId: source, sapId: "000123" });
    },
  );
  it("列表在同源发送查询身份，解包并映射驼峰模型", async () => {
    vi.mocked(fetch).mockResolvedValue(
      ok({
        items: [{ ...view, createdUserName: " 张三 ", createdUserId: "0007" }],
      }),
    );
    const plans = await api.fetchPlanList(true);
    const [path, options] = vi.mocked(fetch).mock.calls[0];
    const url = new URL(String(path), "https://gateway.example");
    expect(url.pathname).toBe("/api/zt/wealth/plans");
    expect(Object.fromEntries(url.searchParams)).toEqual({
      sapId: "000123",
      role: "president",
      bbkId: "branch-a",
    });
    expect(new Headers(options?.headers).get("X-Source-Id")).toBe("RCZT");
    expect(new Headers(options?.headers).get("X-User-Id")).toBe("000123");
    expect(options).not.toHaveProperty("body");
    expect(request).toHaveBeenCalled();
    expect(plans[0]).toMatchObject({
      source: "行长关注",
      createdUserName: "张三",
      createdUserId: "0007",
      publishStatus: "published",
      status: "分发中",
      targetSapIds: ["0001"],
      targets: [
        {
          sapId: "0001",
          name: "客户经理",
          orgName: "",
          bbkId: "recipient-bank",
          bbkOrgId: "recipient-org",
        },
      ],
      items: [
        { id: "skill-a", cronExample: "生成名单", mcpRelations: ["mcp-a"] },
      ],
    });
  });

  it.each([null, "plan/a"])(
    "创建/更新 %s 使用 JSON 身份和驼峰字段",
    async (editingId) => {
      vi.mocked(fetch)
        .mockResolvedValueOnce(
          ok({ id: "plan-a", publishStatus: "publishing" }),
        )
        .mockResolvedValueOnce(ok({ items: [view] }));
      await api.publishPlan(account, draft, editingId, [
        {
          sapId: "0001",
          name: "客户经理",
          orgName: "支行",
          bbkId: "recipient-bank",
          bbkOrgId: "recipient-org",
        },
      ]);
      const [path, options] = vi.mocked(fetch).mock.calls[0];
      expect(path).toBe(
        editingId ? "/api/zt/wealth/plans/plan%2Fa" : "/api/zt/wealth/plans",
      );
      expect(options?.method).toBe(editingId ? "PUT" : "POST");
      expect(JSON.parse(String(options?.body))).toEqual({
        sapId: "000123",
        role: "president",
        bbkId: "branch-a",
        bbkOrgId: "org-a",
        creatorName: "真实姓名",
        sourceId: "RMASSIST",
        agentId: "agent-a",
        name: "经营规划",
        sourceLabel: "行长关注",
        scenes: [
          {
            sceneId: "skill-a",
            sceneName: "经营场景",
            category: "finance",
            itemId: "item-a",
            direction: "方向",
            unShow: 0,
            cycle: "自定义",
            startDate: "2026-10-19",
            endDate: "2026-10-31",
            cronExpr: "0 9 * * *",
            schedule: 1,
            monitorTimeCron: "0 17 * * *",
            finishRate: 60,
            cronExample: "生成名单",
            mcpRelations: ["mcp-a"],
          },
        ],
        targets: [
          {
            sapId: "0001",
            name: "客户经理",
            bbkId: "recipient-bank",
            bbkOrgId: "recipient-org",
          },
        ],
      });
      expect(request).toHaveBeenCalled();
    },
  );

  it("删除传 DELETE JSON 身份，成功后重新查列表", async () => {
    vi.mocked(fetch)
      .mockResolvedValueOnce(ok(true))
      .mockResolvedValueOnce(ok({ items: [] }));
    await api.removePlan("plan/a");
    expect(fetch).toHaveBeenNthCalledWith(
      1,
      "/api/zt/wealth/plans/plan%2Fa",
      expect.objectContaining({
        method: "DELETE",
        body: JSON.stringify({ sapId: "000123" }),
      }),
    );
    expect(fetch).toHaveBeenCalledTimes(2);
  });

  it.each(["400", "403", "404", "409"])(
    "HTTP 200 业务码 %s 写操作抛错且不刷新",
    async (code) => {
      vi.mocked(fetch).mockResolvedValue(
        jsonResponse(JSON.stringify({ code, message: "业务失败", data: null })),
      );
      await expect(
        api.publishPlan(account, draft, null, []),
      ).rejects.toMatchObject({ message: "业务失败", status: Number(code) });
      expect(fetch).toHaveBeenCalledTimes(1);
    },
  );

  it("读取业务失败时严格刷新上抛，普通读取降级", async () => {
    vi.mocked(fetch).mockImplementation(async () =>
      jsonResponse(
        JSON.stringify({ code: 403, message: "不可见", data: null }),
      ),
    );
    await expect(api.fetchPlanList(true)).rejects.toMatchObject({
      status: 403,
    });
    await expect(api.fetchPlanList()).resolves.toEqual([]);
  });

  it("HTTP 失败保留后端文案，成功空数据不能当作完成", async () => {
    vi.mocked(fetch)
      .mockResolvedValueOnce(
        jsonResponse(JSON.stringify({ message: "网关不可用" }), {
          status: 502,
        }),
      )
      .mockResolvedValueOnce(ok(null));
    await expect(api.removePlan("a")).rejects.toMatchObject({
      status: 502,
      message: "网关不可用",
    });
    await expect(api.removePlan("a")).rejects.toThrow();
    expect(fetch).toHaveBeenCalledTimes(2);
  });

  it("取消信号透传，取消后的晚响应不返回旧列表", async () => {
    const controller = new AbortController();
    vi.mocked(fetch).mockImplementation(async (_url, options) => {
      expect(options?.signal).toBe(controller.signal);
      controller.abort();
      return ok({ items: [view] });
    });
    await expect(
      api.fetchPlanList(true, controller.signal),
    ).rejects.toMatchObject({ name: "AbortError" });
  });

  it("网关非 JSON 错误保留 HTTP 状态，删除 false 不作成功处理", async () => {
    vi.mocked(fetch)
      .mockResolvedValueOnce(
        jsonResponse("<html>Bad Gateway</html>", { status: 502 }),
      )
      .mockResolvedValueOnce(ok(false));
    await expect(api.removePlan("a")).rejects.toMatchObject({ status: 502 });
    await expect(api.removePlan("a")).rejects.toThrow("规划删除未完成");
    expect(fetch).toHaveBeenCalledTimes(2);
  });

  it("每次查询使用最新岗位与用户，不复用上一人的身份", async () => {
    vi.mocked(fetch).mockImplementation(async () => ok({ items: [] }));
    await api.fetchPlanList(true);
    useIframeStore
      .getState()
      .setContext({ userId: "000456", positionId: "RB0301", bbk: "branch-b" });
    await api.fetchPlanList(true);
    const url = new URL(
      String(vi.mocked(fetch).mock.calls[1][0]),
      "https://gateway.example",
    );
    expect(Object.fromEntries(url.searchParams)).toEqual({
      sapId: "000456",
      role: "middle",
      bbkId: "branch-b",
    });
  });
});

describe("行长督办策略接口字段", () => {
  it.each([null, "plan-a"])(
    "创建/编辑 %s 提交场景督办字段并从后台返回值回显",
    async (editingId) => {
      const monitoring = {
        cycle: "within7days" as const,
        expectedCompletionRate: 80,
        schedule: {
          type: "weekly" as const,
          hour: 12,
          minute: 30,
          daysOfWeek: ["mon", "wed"],
        },
      };
      const saved = {
        ...view,
        scenes: [
          {
            ...view.scenes[0],
            schedule: 2,
            monitorTimeCron: "30 12 * * mon,wed",
            finishRate: 80,
          },
        ],
      };
      vi.mocked(fetch)
        .mockResolvedValueOnce(
          ok({ id: "plan-a", publishStatus: "publishing" }),
        )
        .mockResolvedValueOnce(ok({ items: [saved] }));
      const result = await api.publishPlan(
        account,
        { ...draft, items: [{ ...draft.items[0], monitoring }] },
        editingId,
        [],
      );
      const body = JSON.parse(String(vi.mocked(fetch).mock.calls[0][1]?.body));
      expect(body.scenes[0]).toMatchObject({
        schedule: 2,
        monitorTimeCron: "30 12 * * mon,wed",
        finishRate: 80,
      });
      expect(body.scenes[0]).not.toHaveProperty("monitoring");
      expect(result.plans[0].items![0].monitoring).toEqual(monitoring);
    },
  );
  it.each(["RB0101", "RB0301"])(
    "非行长 %s 即使条目带旧督办值也不发送三个字段",
    async (positionId) => {
      useIframeStore.setState({ positionId });
      vi.mocked(fetch)
        .mockResolvedValueOnce(
          ok({ id: "plan-a", publishStatus: "publishing" }),
        )
        .mockResolvedValueOnce(ok({ items: [] }));
      await api.publishPlan(
        account,
        {
          ...draft,
          items: [
            {
              ...draft.items[0],
              monitoring: {
                cycle: "today",
                expectedCompletionRate: 80,
                schedule: {
                  type: "daily",
                  hour: 9,
                  minute: 0,
                  daysOfWeek: ["mon"],
                },
              },
            },
          ],
        },
        null,
        [],
      );
      const scene = JSON.parse(String(vi.mocked(fetch).mock.calls[0][1]?.body))
        .scenes[0];
      for (const key of [
        "schedule",
        "monitorTimeCron",
        "finishRate",
        "monitoring",
      ])
        expect(scene).not.toHaveProperty(key);
    },
  );
  it("回显保留已保存的时间和0%，仅有周期时使用17:00", async () => {
    vi.mocked(fetch).mockResolvedValue(
      ok({
        items: [
          view,
          {
            ...view,
            id: "zero",
            scenes: [
              {
                ...view.scenes[0],
                schedule: 1,
                monitorTimeCron: "0 11 * * *",
                finishRate: 0,
              },
            ],
          },
          {
            ...view,
            id: "cycle-only",
            scenes: [{ ...view.scenes[0], schedule: 2 }],
          },
        ],
      }),
    );
    const plans = await api.fetchPlanList(true);
    expect(plans[0].items![0].monitoring).toBeUndefined();
    expect(plans[1].items![0].monitoring).toMatchObject({
      expectedCompletionRate: 0,
      schedule: { type: "daily", hour: 11, minute: 0 },
    });
    expect(plans[2].items![0].monitoring).toMatchObject({
      cycle: "within7days",
      schedule: { type: "daily", hour: 17, minute: 0 },
    });
  });
});

function jsonResponse(body: BodyInit | null, init: ResponseInit = {}) {
  return new Response(body, {
    ...init,
    headers: { "Content-Type": "application/json", ...init.headers },
  });
}

describe("临时规划分行号开关", () => {
  const plans = () => ok({ items: [] });
  const enable = (userId: string) => {
    vi.stubGlobal("__env__", { wealthPlanBbkLookupEnabled: true });
    useIframeStore.getState().setContext({ userId });
  };
  afterEach(() => vi.useRealTimers());

  it("关闭时直接使用原分行", async () => {
    vi.stubGlobal("__env__", { wealthPlanBbkLookupEnabled: false });
    vi.mocked(fetch).mockResolvedValueOnce(plans());
    await api.fetchPlanList(true);
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(vi.mocked(fetch).mock.calls[0][0]).toContain("bbkId=branch-a");
  });

  it("同工号并发和后续请求共享结果，不修改全局身份，不跨工号复用", async () => {
    enable("001001");
    vi.mocked(fetch)
      .mockResolvedValueOnce(ok("110"))
      .mockResolvedValueOnce(plans())
      .mockResolvedValueOnce(plans())
      .mockResolvedValueOnce(plans())
      .mockResolvedValueOnce(ok("100"))
      .mockResolvedValueOnce(plans());
    await Promise.all([api.fetchPlanList(true), api.fetchPlanList(true)]);
    await api.fetchPlanList(true);
    expect(useIframeStore.getState().bbk).toBe("branch-a");
    enable("001002");
    await api.fetchPlanList(true);
    const calls = vi.mocked(fetch).mock.calls;
    expect(calls).toHaveLength(6);
    expect(calls[0][0]).toBe(
      "/api/agent/workspace/get-first-bbk?bbkOrgId=branch-a",
    );
    expect(calls[0][1]?.method).toBe("POST");
    expect(calls[0][1]?.body).toBeUndefined();
    for (const [url] of calls.slice(1, 4)) expect(url).toContain("bbkId=110");
    expect(calls[5][0]).toContain("bbkId=100");
  });

  it("查询失败或返回空值时保留原分行，下次重试", async () => {
    enable("001003");
    vi.mocked(fetch)
      .mockRejectedValueOnce(new Error("offline"))
      .mockResolvedValueOnce(plans())
      .mockResolvedValueOnce(ok("  "))
      .mockResolvedValueOnce(plans())
      .mockResolvedValueOnce(ok("110"))
      .mockResolvedValueOnce(plans());
    for (let i = 0; i < 3; i++) await api.fetchPlanList(true);
    const calls = vi.mocked(fetch).mock.calls;
    expect(calls[1][0]).toContain("bbkId=branch-a");
    expect(calls[3][0]).toContain("bbkId=branch-a");
    expect(calls[5][0]).toContain("bbkId=110");
  });

  it("机构号在 URL 编码，同一用户切换机构重新查询", async () => {
    enable("001008");
    vi.mocked(fetch)
      .mockResolvedValueOnce(ok("001"))
      .mockResolvedValueOnce(plans())
      .mockResolvedValueOnce(ok("002"))
      .mockResolvedValueOnce(plans());
    await api.fetchPlanList(true);
    useIframeStore.getState().setContext({ bbk: "A+B&3" });
    await api.fetchPlanList(true);
    const calls = vi.mocked(fetch).mock.calls;
    expect(calls[1][0]).toContain("bbkId=001");
    expect(calls[2][0]).toBe(
      "/api/agent/workspace/get-first-bbk?bbkOrgId=A%2BB%263",
    );
    expect(calls[3][0]).toContain("bbkId=002");
  });

  it("业务失败即使有 data 也不覆盖原分行", async () => {
    enable("001009");
    vi.mocked(fetch)
      .mockResolvedValueOnce(
        jsonResponse(JSON.stringify({ code: 500, data: "110" })),
      )
      .mockResolvedValueOnce(plans());
    await api.fetchPlanList(true);
    expect(vi.mocked(fetch).mock.calls[1][0]).toContain("bbkId=branch-a");
  });

  it("查询超时后沿用原分行", async () => {
    vi.useFakeTimers();
    enable("001004");
    vi.mocked(fetch)
      .mockImplementationOnce(() => new Promise<Response>(() => {}))
      .mockResolvedValueOnce(plans());
    const pending = api.fetchPlanList(true);
    await vi.advanceTimersByTimeAsync(2000);
    await pending;
    expect(vi.mocked(fetch).mock.calls[1][0]).toContain("bbkId=branch-a");
  });

  it("取消单个请求不影响共享分行查询的其他请求", async () => {
    enable("001007");
    const controller = new AbortController();
    vi.mocked(fetch)
      .mockResolvedValueOnce(ok("110"))
      .mockResolvedValueOnce(plans());
    const cancelled = api.fetchPlanList(true, controller.signal);
    const active = api.fetchPlanList(true);
    controller.abort();
    await expect(cancelled).rejects.toMatchObject({ name: "AbortError" });
    await expect(active).resolves.toEqual([]);
    expect(fetch).toHaveBeenCalledTimes(2);
    expect(vi.mocked(fetch).mock.calls[1][0]).toContain("bbkId=110");
  });

  it("切换身份后不使用前一用户的查询结果发起规划请求", async () => {
    enable("001005");
    vi.mocked(fetch).mockResolvedValueOnce(ok("110"));
    const pending = api.fetchPlanList(true);
    enable("001006");
    await expect(pending).rejects.toMatchObject({ name: "AbortError" });
    expect(fetch).toHaveBeenCalledTimes(1);
  });
});
