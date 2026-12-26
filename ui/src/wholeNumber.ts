/** The whole number a person typed, if it lies in the range; null for anything else. */
export function wholeNumber(text: string, lowest: number, highest: number): number | null {
  const trimmed = text.trim();
  if (!/^\d+$/.test(trimmed)) return null;
  const value = Number(trimmed);
  return value >= lowest && value <= highest ? value : null;
}
