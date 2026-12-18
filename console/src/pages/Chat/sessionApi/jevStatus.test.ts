import { describe, expect, it } from "vitest";
import { convertMessages } from "./index";

describe("console history Jev user status", () => {
  it("carries jev_status from the user message metadata", () => {
    const cards = convertMessages([
      {
        id: "turn-1",
        role: "user",
        content: [{ type: "text", text: "blocked input" }],
        metadata: { jev_status: "blocked" },
      } as any,
    ]);
    const data = cards[0].cards?.[0].data as { jevStatus?: string };
    expect(data.jevStatus).toBe("blocked");
  });

  it("omits jevStatus when metadata is absent", () => {
    const cards = convertMessages([
      {
        id: "turn-1",
        role: "user",
        content: [{ type: "text", text: "normal" }],
      } as any,
    ]);
    const data = cards[0].cards?.[0].data as { jevStatus?: string };
    expect(data.jevStatus).toBeUndefined();
  });
});
