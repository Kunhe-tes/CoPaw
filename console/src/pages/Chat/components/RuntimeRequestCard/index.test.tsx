import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import RuntimeRequestCard from "./index";
import type { ChatRuntimeRequestCardData } from "../../messageMeta";

vi.mock(
  "@/components/agentscope-chat/AgentScopeRuntimeWebUI/core/AgentScopeRuntime/Request/Card",
  () => ({
    default: () => <div data-testid="runtime-request-card" />,
  }),
);

afterEach(cleanup);

describe("RuntimeRequestCard", () => {
  it("passes the Jev status to the user message meta", () => {
    render(
      <RuntimeRequestCard
        data={
          {
            input: [{ role: "user", type: "message", content: [] }],
            jevStatus: "blocked",
          } as unknown as ChatRuntimeRequestCardData
        }
      />,
    );
    expect(screen.getByTestId("jev-user-status").textContent).toBe("已阻断");
  });
});
