import {
  act,
  cleanup,
  render,
  screen,
  fireEvent,
  within,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { CronDispatchWorkersResponse } from "@/api/modules/monitor";
import SharedWorkers from "./SharedWorkers";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it("按空间重算页容量，并保留调整前页面的首条记录", () => {
  let measure = () => {};
  let height = 290;
  vi.stubGlobal(
    "ResizeObserver",
    class {
      constructor(private callback: () => void) {}
      observe(node: Element) {
        if (node.getAttribute("aria-label") === "Worker 调整记录")
          measure = this.callback;
      }
      unobserve() {}
      disconnect() {}
    },
  );
  vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(
    function (this: HTMLElement) {
      return DOMRect.fromRect({ height: this.tagName === "SUMMARY" ? 32 : 0 });
    },
  );
  const value = {
    policies: [],
    current_capacity: [],
    capacity_events: Array.from({ length: 24 }, (_, index) => ({
      id: index + 1,
      error_rate: 0,
    })),
  } as unknown as CronDispatchWorkersResponse;
  render(
    <SharedWorkers
      value={value}
      loading={false}
      scope={{ source: "bank", start: "", end: "", refresh: 0 }}
    />,
  );
  const viewport = screen.getByRole("region", { name: "Worker 调整记录" });
  Object.defineProperty(viewport, "clientHeight", { get: () => height });
  (viewport.firstElementChild as HTMLElement).style.rowGap = "8px";
  const history = within(viewport);
  act(measure);
  expect(history.getAllByLabelText(/查看调整记录/)).toHaveLength(7);
  fireEvent.click(screen.getByTitle("2"));
  expect(history.getByLabelText("查看调整记录 8")).toBeInTheDocument();
  height = 412;
  act(measure);
  expect(history.getAllByLabelText(/查看调整记录/)).toHaveLength(10);
  expect(history.getByLabelText("查看调整记录 8")).toBeInTheDocument();
  expect(screen.getByLabelText("新版容量记录分页")).toBeVisible();
});
it.each([true, false])(
  "Worker 调整详情展示样本明细（有明细：%s）",
  (hasBreakdown) => {
    const value = {
      policies: [],
      current_capacity: [],
      capacity_events: [
        {
          id: 1,
          worker_id: "worker-one",
          source_id: "bank",
          provider_id: "provider",
          model_id: "model",
          strategy_id: "adaptive",
          previous_workers: 3,
          effective_workers: 2,
          min_workers: 1,
          baseline_workers: 2,
          max_workers: 5,
          pending_count: 10,
          claimed_count: 1,
          running_count: 2,
          success_count: 8,
          failure_count: 2,
          subtask_success_count: hasBreakdown ? 5 : null,
          subtask_failure_count: hasBreakdown ? 2 : null,
          error_rate: 0.2,
          avg_latency_ms: 1200,
          decision_reason: "错误率升高",
          matched_rule: { threshold: 0.1 },
          created_at: "2026-10-19T12:00:00+08:00",
        },
      ],
    } as unknown as CronDispatchWorkersResponse;
    render(
      <SharedWorkers
        value={value}
        loading={false}
        scope={{
          source: "bank",
          start: "2026-10-19T00:00:00Z",
          end: "2026-10-20T00:00:00Z",
          refresh: 0,
        }}
      />,
    );
    fireEvent.click(screen.getByText("错误率升高"));
    expect(screen.getByText("Worker ID")).toBeInTheDocument();
    expect(screen.getByText("worker-one")).toBeInTheDocument();
    expect(screen.getByText("等待 / 已领取 / 运行")).toBeInTheDocument();
    expect(
      screen.getByText("主任务 成功 / 失败").nextElementSibling,
    ).toHaveTextContent(hasBreakdown ? "3 / 0" : "—");
    expect(
      screen.getByText("子任务 成功 / 失败").nextElementSibling,
    ).toHaveTextContent(hasBreakdown ? "5 / 2" : "—");
    expect(
      screen.getByText("合计 成功 / 失败").nextElementSibling,
    ).toHaveTextContent("8 / 2");
    expect(screen.getByText("失败率")).toBeInTheDocument();
    expect(screen.getByText("20.00%")).toBeInTheDocument();
    expect(screen.getByText("平均耗时")).toBeInTheDocument();
    expect(screen.getByText("1200 ms")).toBeInTheDocument();
    expect(screen.getByText("命中规则")).toBeInTheDocument();
  },
);
