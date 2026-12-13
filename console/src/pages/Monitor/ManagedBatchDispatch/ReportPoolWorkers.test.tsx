import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import ReportPoolWorkers from "./ReportPoolWorkers";

const api = vi.hoisted(() => ({ reportPoolWorkers: vi.fn() }));
vi.mock("../../../api/modules/managedBatchBoard", () => ({
  managedBatchBoard: api,
}));
vi.mock("./WorkerPolicyPanel", () => ({
  default: () => <div>报告池策略</div>,
}));
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

it("展示报告池占用、容量调整和策略入口", async () => {
  api.reportPoolWorkers.mockResolvedValue({
    occupants: [
      {
        id: 1,
        sap_id: "SAP1",
        source_id: "SRC",
        job_id: "JOB1",
        trace_id: "TR1",
        skill_id: "SK1",
        custuid: "C1",
        cust_name: "张*",
        status: "queued",
        retry_kind: "auto",
        attempt: 1,
        enqueue_time: "2026-12-13T01:00:00Z",
        not_before_at: null,
        started_at: null,
      },
    ],
    total: 1,
    page: 1,
    page_size: 20,
    current_capacity: {
      id: 1,
      worker_id: "worker",
      source_id: "SRC",
      provider_id: "report_pool",
      model_id: "default",
      strategy_id: "standard",
      previous_workers: 1,
      baseline_workers: 2,
      min_workers: 1,
      max_workers: 4,
      effective_workers: 2,
      pending_count: 1,
      claimed_count: 0,
      running_count: 0,
      success_count: 0,
      failure_count: 0,
      error_rate: 0,
      matched_rule: null,
      avg_latency_ms: 0,
      decision_reason: "baseline",
      created_at: "2026-12-13T01:00:00Z",
    },
    capacity_events: [],
    capacity_events_total: 0,
    capacity_page: 1,
    capacity_page_size: 20,
    policy: {
      source_id: "SRC",
      provider_id: "report_pool",
      model_id: "default",
    },
    skills: ["SK1"],
  });

  render(<ReportPoolWorkers source="SRC" refresh={0} />);

  expect(await screen.findByText("当前报告池占用（1）")).toBeVisible();
  expect(screen.getByText("张*")).toBeVisible();
  expect(screen.getByText("排队中")).toBeVisible();
  expect(screen.getByText("2 / 4")).toBeVisible();
  expect(screen.getByText("报告池策略")).toBeVisible();
});
