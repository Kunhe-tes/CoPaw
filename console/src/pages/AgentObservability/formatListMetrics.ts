const formatMillions = (value: number) =>
  (value / 1_000_000).toLocaleString(undefined, { maximumFractionDigits: 6 });

export const formatListDuration = (durationUs: number | null) =>
  durationUs == null ? "—" : `${formatMillions(durationUs)} 秒`;

export const formatListTokens = (
  input: number | null,
  output: number | null,
) => {
  if (input == null || output == null) return "—";

  const total = input + output;
  if (total >= 1_000_000) return `${formatMillions(total)}M Tokens`;

  const thousands = (total / 1_000).toLocaleString(undefined, {
    maximumFractionDigits: 3,
  });
  return `${thousands}K Tokens`;
};
