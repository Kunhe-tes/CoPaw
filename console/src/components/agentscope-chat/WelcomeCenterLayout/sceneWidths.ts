/** Keep natural widths unless a long label can fill the end of a row. */
export function sceneWidths(
  naturalWidths: number[],
  width: number,
  gap: number,
) {
  let remaining = width;
  return naturalWidths.map((natural) => {
    const preferred = Math.min(natural, 240, width);
    if (preferred > remaining && remaining < 120) remaining = width;
    const size = Math.min(preferred, remaining);
    remaining -= size + gap;
    return size;
  });
}
