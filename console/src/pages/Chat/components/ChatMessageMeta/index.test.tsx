import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import ChatMessageMeta from "./index";

afterEach(cleanup);

describe("ChatMessageMeta Jev status", () => {
  it("shows the blocked badge", () => {
    render(
      <ChatMessageMeta
        align="end"
        name="我"
        timestamp={1700000000000}
        jevStatus="blocked"
      />,
    );
    expect(screen.getByTestId("jev-user-status").textContent).toBe("已阻断");
  });

  it("shows the approval-denied badge", () => {
    render(
      <ChatMessageMeta
        align="end"
        name="我"
        timestamp={1700000000000}
        jevStatus="denied_approval"
      />,
    );
    expect(screen.getByTestId("jev-user-status").textContent).toBe(
      "未获批准",
    );
  });

  it("hides the badge for ordinary messages", () => {
    render(<ChatMessageMeta align="end" name="我" />);
    expect(screen.queryByTestId("jev-user-status")).toBeNull();
  });
});
