import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import type { MarketMCPItem } from "../../api/types";
import { MCPCard } from "./MCPCard";

afterEach(cleanup);

const mcp: MarketMCPItem = {
  item_id: "item-1",
  client_key: "weather",
  name: "weather",
  version: "1.0.0",
  creator_id: "creator-id",
  creator_name: "创建人",
  call_count: 0,
  user_count: 0,
};

describe("MCPCard updater display", () => {
  it("shows the latest updater when available", () => {
    render(
      <MCPCard
        mcp={{ ...mcp, updater_name: "更新人" }}
        onOpenDetail={() => {}}
      />,
    );

    expect(screen.getByText("更新人")).toBeInTheDocument();
  });

  it("falls back to the creator when updater is empty", () => {
    render(<MCPCard mcp={mcp} onOpenDetail={() => {}} />);

    expect(screen.getByText("创建人")).toBeInTheDocument();
  });
});
