import { describe, expect, it } from "vitest";
import { sceneWidths } from "./sceneWidths";

describe("sceneWidths", () => {
  it("caps long names and preserves short names", () => {
    expect(sceneWidths([80, 300, 45], 500, 8)).toEqual([80, 240, 45]);
  });

  it("fills the last 120px after the gap, but wraps at 119px", () => {
    expect(sceneWidths([100, 200], 228, 8)).toEqual([100, 120]);
    expect(sceneWidths([100, 200], 227, 8)).toEqual([100, 200]);
  });

  it("packs each row independently and keeps short labels that fit", () => {
    expect(sceneWidths([100, 240, 120, 80, 250], 228, 8)).toEqual([
      100, 120, 120, 80, 228,
    ]);
    expect(sceneWidths([300, 60], 96, 8)).toEqual([96, 60]);
  });
});
