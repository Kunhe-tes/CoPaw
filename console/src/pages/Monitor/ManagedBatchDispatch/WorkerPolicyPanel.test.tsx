import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import WorkerPolicyPanel from "./WorkerPolicyPanel";

const api = vi.hoisted(() => ({
  workerPolicy: vi.fn(),
  saveWorkerPolicy: vi.fn(),
  workerStrategies: vi.fn(),
  createWorkerStrategy: vi.fn(),
  updateWorkerStrategy: vi.fn(),
  deleteWorkerStrategy: vi.fn(),
  workerStrategy: vi.fn(),
}));
vi.mock("../../../api/modules/managedBatchBoard", () => ({
  managedBatchBoard: api,
}));

const policy = {
  source_id: "bank",
  provider_id: "provider",
  model_id: "model",
  enabled: true,
  default_strategy_id: "normal",
  strategy_schedule: [
    { start_time: "15:00", end_time: "17:00", strategy_id: "peak" },
  ],
  strategy: null,
  created_at: null,
  updated_at: null,
};

const normal = {
  strategy_id: "normal",
  description: "标准策略",
  enabled: true,
  revision: "normal-1",
  min_workers: 1,
  baseline_workers: 2,
  max_workers: 4,
  adjust_interval_seconds: 300,
  feedback_window_seconds: 300,
  stale_execution_seconds: 7200,
  error_rate_rules: [],
};
const peak = {
  ...normal,
  strategy_id: "peak",
  description: "高峰策略",
  revision: "peak-1",
  baseline_workers: 8,
  max_workers: 20,
  error_rate_rules: [
    { min_error_rate: 0, max_error_rate: 0.02, operation: "add", value: 3 },
  ],
};

afterEach(cleanup);
beforeEach(() => {
  vi.clearAllMocks();
  api.workerPolicy.mockResolvedValue({
    ...policy,
    revision: "revision-1",
    editable: true,
    checked_at: "2026-12-08T15:30:00Z",
    strategies: [{ strategy_id: "peak" }, { strategy_id: "normal" }],
    active_strategy: peak,
  });
  api.workerStrategies.mockResolvedValue({
    editable: true,
    items: [normal, peak],
  });
  api.workerStrategy.mockImplementation(async (_source, id: string) =>
    id === "peak" ? peak : normal,
  );
  api.saveWorkerPolicy.mockResolvedValue(undefined);
});

it("同一个池配置下拉列表可选择模型池和个人报告池", async () => {
  render(
    <WorkerPolicyPanel
      policies={[
        policy,
        { ...policy, provider_id: "report_pool", model_id: "default" },
      ]}
      loading={false}
      source="bank"
    />,
  );
  expect(screen.getByText("模型池 · provider / model")).toBeVisible();
  fireEvent.mouseDown(screen.getByRole("combobox", { name: "选择池" }));
  fireEvent.click(await screen.findByText("个人报告池 · report_pool / default"));
  await waitFor(() =>
    expect(api.workerPolicy).toHaveBeenLastCalledWith(
      "bank",
      { provider_id: "report_pool", model_id: "default" },
      expect.any(AbortSignal),
    ),
  );
});

it("池配置直接展示生效策略和时段，并在原页签编辑与预览策略", async () => {
  const onSaved = vi.fn();
  render(
    <WorkerPolicyPanel
      policies={[policy]}
      loading={false}
      source="bank"
      onSaved={onSaved}
    />,
  );
  expect(await screen.findByText("当前生效策略")).toBeInTheDocument();
  expect(screen.getByText("增加 3")).toBeInTheDocument();
  expect(screen.getByText("[0%, 2%)")).toBeInTheDocument();
  expect(screen.getByText("23:00")).toBeInTheDocument();
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "编辑池配置" }));
  const end = await screen.findByLabelText("时段 1 结束");
  expect(end).toHaveValue("01:00");
  fireEvent.change(end, { target: { value: "02:30" } });
  fireEvent.click(screen.getByRole("button", { name: "查看时段 1 策略详情" }));
  const title = await screen.findByText("策略详情", { exact: true });
  const dialog = within(title.closest<HTMLElement>('[role="dialog"]')!);
  expect(await dialog.findByText("1 / 8 / 20")).toBeInTheDocument();
  fireEvent.mouseDown(dialog.getByRole("combobox", { name: "预览策略" }));
  fireEvent.click(
    await screen.findByText("normal", {
      selector: ".ant-select-item-option-content",
    }),
  );
  expect(await dialog.findByText("1 / 2 / 4")).toBeInTheDocument();
  fireEvent.click(dialog.getByRole("button", { name: "选用该策略" }));
  expect(screen.getByLabelText("时段 1 结束")).toHaveValue("02:30");
  expect(api.saveWorkerPolicy).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "保存配置" }));
  await waitFor(() => expect(onSaved).toHaveBeenCalledOnce());
  expect(api.saveWorkerPolicy).toHaveBeenCalledWith("bank", policy, {
    revision: "revision-1",
    default_strategy_id: "normal",
    strategy_schedule: [
      { start_time: "15:00", end_time: "18:30", strategy_id: "normal" },
    ],
  });
}, 25000);

it("调度策略页签可添加、修改和删除策略，同时保留模型配置草稿", async () => {
  let items = [normal, peak];
  api.workerStrategies.mockImplementation(async () => ({
    editable: true,
    items,
  }));
  api.createWorkerStrategy.mockImplementation(async (_source, values) => {
    const option = { ...normal, ...values, revision: "morning-1" };
    items = [...items, option];
    return option;
  });
  api.updateWorkerStrategy.mockImplementation(async (_source, values) => {
    const option = { ...normal, ...values, revision: "morning-2" };
    items = items.map((item) =>
      item.strategy_id === option.strategy_id ? option : item,
    );
    return option;
  });
  api.deleteWorkerStrategy.mockImplementation(async (_source, strategy) => {
    items = items.filter((item) => item.strategy_id !== strategy.strategy_id);
  });
  render(
    <WorkerPolicyPanel policies={[policy]} loading={false} source="bank" />,
  );
  fireEvent.click(await screen.findByRole("button", { name: "编辑池配置" }));
  fireEvent.change(await screen.findByLabelText("时段 1 结束"), {
    target: { value: "02:30" },
  });
  fireEvent.click(screen.getByRole("tab", { name: "调度策略" }));
  expect(await screen.findByText("标准策略")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "添加策略" }));
  fireEvent.change(await screen.findByLabelText("策略 ID"), {
    target: { value: "morning" },
  });
  fireEvent.click(screen.getByRole("button", { name: "添加规则" }));
  fireEvent.change(screen.getByLabelText("规则 1 上限（%）"), {
    target: { value: "2" },
  });
  fireEvent.click(screen.getByRole("button", { name: "创建策略" }));
  await waitFor(() =>
    expect(api.createWorkerStrategy).toHaveBeenCalledWith(
      "bank",
      expect.objectContaining({
        strategy_id: "morning",
        error_rate_rules: [expect.objectContaining({ max_error_rate: 0.02 })],
      }),
    ),
  );
  fireEvent.click(await screen.findByRole("button", { name: "编辑策略" }));
  expect(await screen.findByLabelText("策略 ID")).toHaveValue("morning");
  fireEvent.change(screen.getByLabelText("最大 Worker"), {
    target: { value: "9" },
  });
  fireEvent.click(screen.getByRole("button", { name: "保存策略" }));
  await waitFor(() =>
    expect(api.updateWorkerStrategy).toHaveBeenCalledWith(
      "bank",
      expect.objectContaining({ max_workers: 9 }),
      "morning-1",
    ),
  );
  fireEvent.click(await screen.findByRole("button", { name: "删除策略" }));
  fireEvent.click(await screen.findByRole("button", { name: /删\s*除$/ }));
  await waitFor(() =>
    expect(api.deleteWorkerStrategy).toHaveBeenCalledWith(
      "bank",
      expect.objectContaining({
        strategy_id: "morning",
        revision: "morning-2",
      }),
    ),
  );
  fireEvent.click(screen.getByRole("tab", { name: "池配置" }));
  expect(await screen.findByLabelText("时段 1 结束")).toHaveValue("02:30");
  expect(api.saveWorkerPolicy).not.toHaveBeenCalled();
}, 55000);
