const formatFixed = (value: number) => value.toFixed(2);

export const formatListDuration = (durationUs: number | null) =>
  durationUs == null ? "—" : formatFixed(durationUs / 1_000_000);

export const formatListTokens = (
  input: number | string | null,
  output: number | string | null,
) => {
  if (input == null || output == null) return "—";

  const total = Number(input) + Number(output);
  if (!Number.isFinite(total)) return "—";
  if (total >= 1_000) {
    const thousands = Math.round(total / 1_000);
    if (thousands >= 1_000) return `${Math.round(thousands / 1_000)}M`;
    return `${thousands}K`;
  }
  return String(Math.round(total));
};
