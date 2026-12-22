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
import { useIframeStore } from "@/stores/iframeStore";
import { setCurrentUserId } from "@/utils/identity";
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

describe("personal Answer Closure identity changes", () => {
  const requests: Array<{ method: string; userId: string; sourceId: string }> =
    [];

  beforeEach(() => {
    requests.length = 0;
    window.__env__ = { baseUrl: "http://test" };
    useIframeStore.getState().setContext({ userId: null, source: "bank" });
    setCurrentUserId("alice");
    vi.stubGlobal(
      "fetch",
      vi.fn(async (_url: string, init: RequestInit = {}) => {
        const headers = new Headers(init.headers);
        const userId = headers.get("X-User-Id") || "";
        const sourceId = headers.get("X-Source-Id") || "";
        const method = init.method || "GET";
        requests.push({ method, userId, sourceId });

        const preference =
          method === "PUT"
            ? JSON.parse(String(init.body)).answer_closure_assessment
            : userId === "alice"
            ? "inherit"
            : "on";
        return Response.json({
          answer_closure_assessment: {
            preference,
            source_default: true,
            effective: preference === "on" || preference === "inherit",
          },
        });
      }),
    );
  });

  afterEach(() => {
    cleanup();
    useIframeStore.getState().setContext({ userId: null, source: null });
    vi.unstubAllGlobals();
  });

  it("reloads and saves under the session identity published by its writer", async () => {
    render(<Harness />);
    await waitFor(() =>
      expect(screen.getByTestId("summary").textContent).toBe("inherit"),
    );

    fireEvent.click(screen.getByLabelText("关闭"));
    act(() => setCurrentUserId("bob"));

    await waitFor(() =>
      expect(screen.getByTestId("summary").textContent).toBe("on"),
    );
    expect(screen.getByLabelText("开启")).toBeChecked();
    fireEvent.click(screen.getByRole("button", { name: "保存个人设置" }));

    await waitFor(() =>
      expect(requests).toContainEqual({
        method: "PUT",
        userId: "bob",
        sourceId: "bank",
      }),
    );
    expect(requests.filter((request) => request.method === "GET")).toEqual([
      { method: "GET", userId: "alice", sourceId: "bank" },
      { method: "GET", userId: "bob", sourceId: "bank" },
    ]);
  });
});
