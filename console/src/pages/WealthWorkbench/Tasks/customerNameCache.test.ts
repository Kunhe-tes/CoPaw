import { afterEach, beforeEach, expect, it, vi } from "vitest";
import * as api from "../api";
import { CustomerNameCache } from "./customerNameCache";

let cache: CustomerNameCache;
beforeEach(() => {
  vi.useFakeTimers();
  cache = new CustomerNameCache("user1:110");
});
afterEach(() => {
  cache.clear();
  vi.restoreAllMocks();
  vi.useRealTimers();
});

it("姓名从成功返回起缓存五分钟，命中不续期", async () => {
  const lookup = vi
    .spyOn(api, "fetchCustomerName")
    .mockResolvedValueOnce("甲")
    .mockResolvedValueOnce("乙");
  expect(await cache.lookup("u")).toBe("甲");
  vi.advanceTimersByTime(299999);
  expect(await cache.lookup("u")).toBe("甲");
  vi.advanceTimersByTime(1);
  expect(await cache.lookup("u")).toBe("乙");
  expect(lookup).toHaveBeenCalledTimes(2);
});

it("最多缓存 50 位客户，优先淘汰最久未使用的姓名", async () => {
  const lookup = vi.spyOn(api, "fetchCustomerName").mockResolvedValue("姓名");
  for (let i = 0; i < 50; i++) await cache.lookup(String(i));
  await cache.lookup("0");
  await cache.lookup("50");
  await cache.lookup("0");
  expect(lookup).toHaveBeenCalledTimes(51);
  await cache.lookup("1");
  expect(lookup).toHaveBeenCalledTimes(52);
});

it("失败和空结果均允许重试", async () => {
  vi.spyOn(api, "fetchCustomerName")
    .mockRejectedValueOnce(new Error("failed"))
    .mockResolvedValueOnce(null)
    .mockResolvedValueOnce("甲");
  await expect(cache.lookup("u")).rejects.toThrow("failed");
  expect(await cache.lookup("u")).toBeNull();
  expect(await cache.lookup("u")).toBe("甲");
});

it("清理时取消请求并丢弃迟到的结果", async () => {
  const lookup = vi
    .spyOn(api, "fetchCustomerName")
    .mockResolvedValueOnce("旧姓名")
    .mockResolvedValueOnce("新姓名");
  const old = cache.lookup("u");
  cache.clear();
  expect(lookup.mock.calls[0][1].aborted).toBe(true);
  expect(await old).toBeNull();
  expect(await cache.lookup("u")).toBe("新姓名");
});

it("同一客户共用超时期限，超时不取消其他客户，也不缓存迟到结果", async () => {
  let finish!: (value: string) => void;
  const lookup = vi
    .spyOn(api, "fetchCustomerName")
    .mockImplementationOnce(
      () =>
        new Promise<string>((resolve) => {
          finish = resolve;
        }),
    )
    .mockImplementationOnce(
      () =>
        new Promise<string>((resolve) => setTimeout(() => resolve("乙"), 2000)),
    )
    .mockResolvedValueOnce("新姓名");
  const first = cache.lookup("a");
  vi.advanceTimersByTime(4000);
  expect(cache.lookup("a")).toBe(first);
  const other = cache.lookup("b");
  vi.advanceTimersByTime(1000);
  await expect(first).rejects.toThrow("超时");
  expect(lookup.mock.calls[0][1].aborted).toBe(true);
  expect(lookup.mock.calls[1][1].aborted).toBe(false);
  finish("旧姓名");
  vi.advanceTimersByTime(1000);
  expect(await other).toBe("乙");
  expect(await cache.lookup("a")).toBe("新姓名");
});
