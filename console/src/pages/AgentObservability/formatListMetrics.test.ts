import { expect, it } from "vitest";
import { formatListTokens } from "./formatListMetrics";

it.each([
  [0, 0, "0.00"],
  [0, 1, "1.00"],
  [999_998, 1, "1000.00K"],
  [999_999, 1, "1.00M"],
  [1_000_000, 1, "1.00M"],
  [null, 1, "—"],
  [1, null, "—"],
] as const)(
  "formats %s input and %s output tokens as %s",
  (input, output, label) => {
    expect(formatListTokens(input, output)).toBe(label);
  },
);
