import { expect, it } from "vitest";
import { formatListTokens } from "./formatListMetrics";

it.each([
  [0, 0, "0"],
  [0, 1, "1"],
  [999, 0, "999"],
  [1_000, 0, "1K"],
  [1_999, 0, "2K"],
  [1_234, 567, "2K"],
  [999_499, 0, "999K"],
  [999_500, 0, "1M"],
  [999_998, 1, "1M"],
  [999_999, 1, "1M"],
  [1_000_000, 1, "1M"],
  [null, 1, "—"],
  [1, null, "—"],
  [Number.NaN, 0, "—"],
  [Number.POSITIVE_INFINITY, 0, "—"],
] as const)(
  "formats %s input and %s output tokens as %s",
  (input, output, label) => {
    expect(formatListTokens(input, output)).toBe(label);
  },
);

it("coerces numeric strings from list responses", () => {
  expect(formatListTokens("10039", "26")).toBe("10K");
});
