import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { managedBatchBoard } from "@/api/modules/managedBatchBoard";
import MemberAttempts from "./MemberAttempts";

vi.mock("@/api/modules/managedBatchBoard", () => ({
  managedBatchBoard: { memberAttempts: vi.fn(), attemptSubtasks: vi.fn(), attemptSubtaskDetail: vi.fn() },
}));
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

const target = { source: "bank", batchId: "batch-a", memberId: "member-a" };

it("历史子任务失败按原执行 ID 查询，详情按需展示单条客户与技能字段", async () => {
  const original = { ...target, executionId: "first" };
  vi.mocked(managedBatchBoard.memberAttempts).mockResolvedValue({
    items: [
      {
        execution_id: "first",
        business_attempt: 1,
        current: false,
        status: "success",
        settled_status: "error",
        settled_error_code: "cron_async_subtasks_failed",
        started_at: null,
        finished_at: null,
        error_type: "Prompt",
        error_message: "子任务执行失败",
      },
    ],
  });
  vi.mocked(managedBatchBoard.attemptSubtasks).mockResolvedValue({
    total: 1,
    items: [
      {
        task_id: "async-task",
        status: "FAIL",
        started_at: null,
        finished_at: null,
        error_type: "Prompt",
        error_reason: "模型无响应",
      },
    ],
  });
  vi.mocked(managedBatchBoard.attemptSubtaskDetail).mockResolvedValue({
    task_id: "async-task",
    cust_nm: "测试客户",
    custuid: "customer-1",
    bbk_org_id: "001",
    factory_trace_id: "factory-1",
    skill_ids: ["skill-1"],
  });
  render(<MemberAttempts {...target} count={1} />);
  fireEvent.click(
    screen.getByRole("button", { name: "重试次数 1，查看尝试历史" }),
  );
  fireEvent.click(
    await screen.findByRole("button", { name: "查看第 1 次尝试的子任务列表" }),
  );
  expect(await screen.findByText("模型无响应")).toBeInTheDocument();
  expect(managedBatchBoard.attemptSubtasks).toHaveBeenCalledWith(
    original,
    1,
    20,
    expect.any(AbortSignal),
  );
  expect(managedBatchBoard.attemptSubtaskDetail).not.toHaveBeenCalled();
  fireEvent.click(
    screen.getByRole("button", { name: "查看子任务 async-task 详情" }),
  );
  expect(await screen.findByText("测试客户")).toBeInTheDocument();
  for (const field of ["customer-1", "001", "factory-1", "skill-1"]) {
    expect(screen.getByText(field)).toBeInTheDocument();
  }
  expect(managedBatchBoard.attemptSubtaskDetail).toHaveBeenCalledWith(
    original,
    "async-task",
    expect.any(AbortSignal),
  );
}, 20000);

it("零次重试没有按钮；点击正数才读取该成员业务尝试", async () => {
  vi.mocked(managedBatchBoard.memberAttempts).mockResolvedValue({
    items: [
      { execution_id: "first", business_attempt: 1, current: false, status: "error",
        settled_status: "error", started_at: null, finished_at: null,
        error_type: "Prompt", error_message: "旧尝试失败" },
      { execution_id: "retry", business_attempt: 2, current: true, status: "success",
        settled_status: "success", started_at: null, finished_at: null,
        error_type: null, error_message: "" },
    ],
  });
  const { rerender } = render(<MemberAttempts {...target} count={0} />);
  expect(screen.getByText("重试次数：0")).toBeInTheDocument();
  expect(screen.queryByRole("button")).toBeNull();
  rerender(<MemberAttempts {...target} count={1} />);
  expect(managedBatchBoard.memberAttempts).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "重试次数 1，查看尝试历史" }));
  expect(await screen.findByText("首次执行")).toBeInTheDocument();
  expect(screen.getByText("重试 1")).toBeInTheDocument();
  expect(screen.getByText("当前")).toBeInTheDocument();
  expect(screen.getByText("旧尝试失败")).toBeInTheDocument();
  expect(managedBatchBoard.memberAttempts).toHaveBeenCalledWith(
    "bank", "batch-a", "member-a", expect.any(AbortSignal),
  );
});
