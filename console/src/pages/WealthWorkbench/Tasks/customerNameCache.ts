import { fetchCustomerName } from "../api";

const REQUEST_TIMEOUT_MS = 5000;
const TTL_MS = 5 * 60 * 1000;
const MAX_CUSTOMERS = 50;

interface Entry {
  name: string;
  expiresAt: number;
  timer: ReturnType<typeof setTimeout>;
}

// 每个任务页身份独享一个实例，行和分组之间共享查询。
export class CustomerNameCache {
  private names = new Map<string, Entry>();
  private pending = new Map<
    string,
    { request: Promise<string | null>; cancel: () => void }
  >();

  constructor(readonly scope: string) {}

  private remove(uid: string) {
    clearTimeout(this.names.get(uid)?.timer);
    this.names.delete(uid);
  }

  peek(uid: string): string | undefined {
    const hit = this.names.get(uid);
    return hit && hit.expiresAt > Date.now() ? hit.name : undefined;
  }

  lookup(uid: string): Promise<string | null> {
    const hit = this.names.get(uid);
    if (hit && hit.expiresAt > Date.now()) {
      // 更新最近使用顺序，过期时间仍从接口成功返回时算起。
      this.names.delete(uid);
      this.names.set(uid, hit);
      return Promise.resolve(hit.name);
    }
    if (hit) this.remove(uid);

    const pending = this.pending.get(uid);
    if (pending) return pending.request;

    const controller = new AbortController();
    const { signal } = controller;
    let timer: ReturnType<typeof setTimeout>;
    const timeout = new Promise<never>((_, reject) => {
      timer = setTimeout(() => {
        controller.abort();
        reject(new Error("客户姓名查询超时"));
      }, REQUEST_TIMEOUT_MS);
    });
    const request = Promise.race([fetchCustomerName(uid, signal), timeout])
      .then((name) => {
        if (signal.aborted || !name) return null;
        const oldest = this.names.keys().next().value;
        if (this.names.size >= MAX_CUSTOMERS && oldest !== undefined) {
          this.remove(oldest);
        }
        this.names.set(uid, {
          name,
          expiresAt: Date.now() + TTL_MS,
          timer: setTimeout(() => this.remove(uid), TTL_MS),
        });
        return name;
      })
      .finally(() => {
        clearTimeout(timer);
        if (this.pending.get(uid)?.request === request)
          this.pending.delete(uid);
      });
    this.pending.set(uid, {
      request,
      cancel: () => {
        clearTimeout(timer);
        controller.abort();
      },
    });
    return request;
  }

  clear() {
    for (const pending of this.pending.values()) pending.cancel();
    this.pending.clear();
    for (const uid of this.names.keys()) this.remove(uid);
  }
}
