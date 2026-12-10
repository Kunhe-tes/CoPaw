import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import CustomerListView from "./index";
import { useWealthStore } from "../WealthWorkbench/store";

vi.mock("@/access/AuthGuard", () => ({
  default: ({ children }: { children: React.ReactNode }) => children,
}));
vi.mock("../WealthWorkbench/Tasks", () => ({
  default: ({ businessOnly }: { businessOnly?: boolean }) => (
    <div data-testid="tasks" data-business-only={String(businessOnly)} />
  ),
}));

beforeEach(() => {
  useWealthStore.setState(useWealthStore.getInitialState(), true);
});

afterEach(() => {
  cleanup();
  useWealthStore.setState(useWealthStore.getInitialState(), true);
});

it("复用智拓今日任务，并以独立经营视角参数初始化", async () => {
  const init = vi.fn(async () => {
    useWealthStore.setState({ initialized: true, standaloneTasks: true });
  });
  useWealthStore.setState({ init });

  render(<CustomerListView />);

  await waitFor(() => {
    expect(init).toHaveBeenCalledWith({ role: "rm", standaloneTasks: true });
  });
  expect(await screen.findByTestId("tasks")).toHaveAttribute(
    "data-business-only",
    "true",
  );
});
