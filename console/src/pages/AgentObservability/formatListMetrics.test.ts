import { expect, it } from "vitest";
import { formatListTokens } from "./formatListMetrics";

it.each([
  [0, 0, "0K Tokens"],
  [0, 1, "0.001K Tokens"],
  [999_998, 1, "999.999K Tokens"],
  [999_999, 1, "1M Tokens"],
  [1_000_000, 1, "1.000001M Tokens"],
  [null, 1, "—"],
  [1, null, "—"],
] as const)(
  "formats %s input and %s output tokens as %s",
  (input, output, label) => {
    expect(formatListTokens(input, output)).toBe(label);
  },
);
