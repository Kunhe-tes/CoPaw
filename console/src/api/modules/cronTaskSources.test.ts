import { beforeEach, describe, expect, it, vi } from "vitest";
import { schedulerCronApi } from "./schedulerCron";
import {
  loadTaskSource,
  resolveTaskOrigin,
} from "./cronTaskSources";
import { request } from "../request";
import type { ManagedJob } from "../types/schedulerCron";

vi.mock("./schedulerCron", () => ({ schedulerCronApi: { listAll: vi.fn() } }));
vi.mock("../request", () => ({ request: vi.fn() }));
const context = {
  actor_id: "u",
  tenant_id: "u",
  source_id: "s",
  agent_id: "a",
};
const legacy = { id: "same", name: "旧任务" } as ManagedJob;
const managed = {
  ...legacy,
  name: "新任务",
  management_owner: "scheduler",
  definition_version: 2,
  management_version: 3,
  ...context,
} as ManagedJob;
beforeEach(() => vi.clearAllMocks());

describe("Chat 任务来源", () => {
  it("旧任务查询已退役，且只加载新版列表", async () => {
    const controller = new AbortController();
    vi.mocked(schedulerCronApi.listAll).mockResolvedValue([managed]);
    expect(await loadTaskSource("legacy", context, controller.signal)).toEqual([]);
    expect((await loadTaskSource("scheduler", context, controller.signal)).map((job) => job.name)).toEqual(["新任务"]);
    expect(schedulerCronApi.listAll).toHaveBeenCalledWith(context, {
      signal: controller.signal,
    });
  });
  it("新版返回 legacy 快照或不完整的管理身份时不能打成新版来源", async () => {
    vi.mocked(schedulerCronApi.listAll).mockResolvedValue([
      { ...managed, management_owner: "legacy" } as never,
    ]);
    await expect(loadTaskSource("scheduler", context)).rejects.toThrow("invalid_managed_task_identity");
  });
});

describe("报告只有任务 ID 时只读确认归属", () => {
  it("只使用新版详情确认任务归属", async () => {
    vi.mocked(request).mockImplementation(async (path) => {
      if (path.startsWith("/cron/"))
        throw Object.assign(new Error("not found"), { status: 404 });
      return {
        management_owner: "scheduler",
        agent_id: "a",
        spec: { id: "same", tenant_id: "u", source_id: "s" },
      };
    });
    await expect(resolveTaskOrigin(context, "same")).resolves.toMatchObject({
      owner: "scheduler",
      context,
    });
    expect(request).toHaveBeenCalledTimes(1);
    expect(request).toHaveBeenCalledWith("/scheduler/cron/jobs/same", expect.anything());
    expect(
      vi
        .mocked(request)
        .mock.calls.every(
          ([, options]) => !options?.method || options.method === "GET",
        ),
    ).toBe(true);
  });
  it("新版详情不属于当前身份或不可用时拒绝标读", async () => {
    vi.mocked(request).mockResolvedValue({
      management_owner: "scheduler",
      agent_id: "other",
      spec: { id: "same", tenant_id: "u", source_id: "s" },
    });
    await expect(resolveTaskOrigin(context, "same")).rejects.toThrow(
      "无法确认",
    );
    vi.mocked(request).mockImplementation(async (path) => {
      if (path.startsWith("/scheduler/"))
        throw Object.assign(new Error("unavailable"), { status: 503 });
      return { spec: { id: "same" } };
    });
    await expect(resolveTaskOrigin(context, "same")).rejects.toThrow(
      "unavailable",
    );
    expect(
      vi.mocked(request).mock.calls.every(([, options]) => !options?.method),
    ).toBe(true);
  });
});
