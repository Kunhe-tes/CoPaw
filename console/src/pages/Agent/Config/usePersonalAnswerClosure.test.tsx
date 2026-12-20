import React from "react";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  get: vi.fn(),
  update: vi.fn(),
  userId: "alice",
  iframeUserId: "alice",
  iframeSourceId: "bank",
}));

vi.mock("@/api/modules/personalConfig", () => ({
  personalConfigApi: { get: mocks.get, update: mocks.update },
}));
vi.mock("@/utils/identity", () => ({
  getUserId: () => mocks.userId,
  subscribeCurrentUserId: (callback: () => void) => {
    window.addEventListener("swe:current-user-id-change", callback);
    return () =>
      window.removeEventListener("swe:current-user-id-change", callback);
  },
}));
vi.mock("@/stores/iframeStore", () => ({
  useIframeStore: (selector: (state: Record<string, string>) => string) =>
    selector({
      userId: mocks.iframeUserId,
      source: mocks.iframeSourceId,
    }),
}));

import { PersonalAnswerClosureControl } from "./PersonalAnswerClosureControl";
import { usePersonalAnswerClosure } from "./usePersonalAnswerClosure";

function Harness() {
  const preference = usePersonalAnswerClosure();
  return (
    <>
      <output data-testid="summary">
        {preference.assessment?.preference ?? "unloaded"}
      </output>
      <PersonalAnswerClosureControl
        {...preference}
        onPreferenceChange={preference.setPreference}
        onSave={() => void preference.save()}
        onRetry={() => void preference.load()}
      />
    </>
  );
}

const inheritedOn = {
  answer_closure_assessment: {
    preference: "inherit" as const,
    source_default: true,
    effective: true,
  },
};

beforeEach(() => {
  vi.clearAllMocks();
  mocks.userId = "alice";
  mocks.iframeUserId = "alice";
  mocks.iframeSourceId = "bank";
  mocks.get.mockResolvedValue(inheritedOn);
  mocks.update.mockImplementation(async (preference) => ({
    answer_closure_assessment: {
      preference,
      source_default: true,
      effective: preference === "on" || preference === "inherit",
    },
  }));
});
afterEach(cleanup);

describe("personal Answer Closure preference", () => {
  it("loads the source default and independently saves a personal override", async () => {
    render(<Harness />);

    await screen.findByText(/来源默认：开启/);
    expect(screen.getByText(/当前生效：开启/)).toBeTruthy();
    fireEvent.click(screen.getByLabelText("关闭"));
    fireEvent.click(screen.getByRole("button", { name: "保存个人设置" }));

    await waitFor(() =>
      expect(mocks.update).toHaveBeenCalledWith("off", {
        userId: "alice",
        sourceId: "bank",
      }),
    );
    await waitFor(() =>
      expect(screen.getByTestId("summary").textContent).toBe("off"),
    );
  });

  it("keeps the selected value after a save failure and allows retry", async () => {
    mocks.update.mockRejectedValueOnce(new Error("保存失败"));
    render(<Harness />);
    await screen.findByText(/来源默认：开启/);

    fireEvent.click(screen.getByLabelText("开启"));
    fireEvent.click(screen.getByRole("button", { name: "保存个人设置" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("保存失败");
    expect(screen.getByLabelText("开启")).toBeChecked();
    fireEvent.click(screen.getByRole("button", { name: "保存个人设置" }));
    await waitFor(() => expect(mocks.update).toHaveBeenCalledTimes(2));
  });

  it("shows a permission-limited state when the personal endpoint rejects access", async () => {
    mocks.get.mockRejectedValueOnce(
      Object.assign(new Error("Forbidden"), { status: 403 }),
    );
    render(<Harness />);

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "当前身份无权访问个人设置",
    );
    expect(screen.getByRole("button", { name: "重试加载" })).toBeTruthy();
  });

  it("reloads for a user switch on the same source and ignores an older response", async () => {
    let resolveOld!: (value: typeof inheritedOn) => void;
    mocks.get
      .mockImplementationOnce(
        () => new Promise((resolve) => (resolveOld = resolve)),
      )
      .mockResolvedValueOnce({
        answer_closure_assessment: {
          preference: "off",
          source_default: true,
          effective: false,
        },
      });
    const view = render(<Harness />);

    mocks.userId = "bob";
    mocks.iframeUserId = "bob";
    view.rerender(<Harness />);
    await waitFor(() =>
      expect(screen.getByTestId("summary").textContent).toBe("off"),
    );

    await act(async () => resolveOld(inheritedOn));
    expect(screen.getByTestId("summary").textContent).toBe("off");
  });

  it("clears a pending save after returning to the original identity", async () => {
    let finishSave!: (value: typeof inheritedOn) => void;
    mocks.update.mockImplementationOnce(
      () => new Promise((resolve) => (finishSave = resolve)),
    );
    const view = render(<Harness />);
    fireEvent.click(
      await screen.findByRole("button", { name: "保存个人设置" }),
    );
    expect(screen.getByRole("button", { name: "保存中…" })).toBeTruthy();

    mocks.iframeUserId = "bob";
    view.rerender(<Harness />);
    await screen.findByText(/来源默认：开启/);
    mocks.iframeUserId = "alice";
    view.rerender(<Harness />);
    await waitFor(() => expect(mocks.get).toHaveBeenCalledTimes(3));

    await act(async () => finishSave(inheritedOn));
    const save = await screen.findByRole("button", { name: "保存个人设置" });
    fireEvent.click(save);
    await waitFor(() => expect(mocks.update).toHaveBeenCalledTimes(2));
  });

  it("keeps the native preference radios focusable for keyboard users", async () => {
    render(<Harness />);
    const inherit = await screen.findByLabelText("继承系统设置");
    inherit.focus();
    expect(document.activeElement).toBe(inherit);
    expect(inherit.getAttribute("type")).toBe("radio");
    expect(screen.getByLabelText("开启").getAttribute("type")).toBe("radio");
  });
});
