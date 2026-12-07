import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import ChatNotificationPermissionLink from "./ChatNotificationPermissionLink";

beforeEach(() => {
  localStorage.clear();
  vi.stubGlobal("isSecureContext", true);
  vi.stubGlobal(
    "Notification",
    Object.assign(vi.fn(), { permission: "default" }),
  );
});

afterEach(() => {
  cleanup();
  localStorage.clear();
  vi.unstubAllGlobals();
});

function renderLink() {
  return render(
    <MemoryRouter>
      <ChatNotificationPermissionLink />
    </MemoryRouter>,
  );
}

it("remembers dismissal and keeps the bell's tooltip available on focus", async () => {
  const firstVisit = renderLink();
  expect(
    screen.getByText("点击铃铛按钮开启回复提醒。", { exact: false }),
  ).toBeTruthy();
  expect(document.querySelector(".ant-popover-arrow")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "知道了" }));
  firstVisit.unmount();

  renderLink();
  expect(screen.queryByRole("button", { name: "知道了" })).toBeNull();
  fireEvent.focus(screen.getByRole("link", { name: "开启回复提醒" }));
  expect(await screen.findByText("开启回复提醒")).toBeTruthy();
});
