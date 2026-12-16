/** A value a person can compare with the display or the app of the device. */
export interface CompareRow {
  point: string;
  /** The name of the value in the language of the user. */
  label: string;
  /** The value as shown, without its unit. */
  value: string;
  unit: string | null;
  /** Valid, plausible and not zero: worth comparing. */
  comparable: boolean;
}

const RANK: Record<string, number> = { W: 0, kW: 0, V: 2 };
const ENERGY = new Set(["Wh", "kWh"]);
/** The energy of today, as plugins name it; a lifetime counter is not easy to read off a display. */
const TODAY = /today|daily|heute/i;

function rank(row: CompareRow): number {
  if (row.unit !== null && ENERGY.has(row.unit)) return TODAY.test(row.point) ? 1 : 3;
  return row.unit === null ? 3 : (RANK[row.unit] ?? 3);
}

/** The values to ask about: comparable ones, power first, then the energy of today, then voltage,
 * then the rest, each in the order given; at most `count`. */
export function pickCompared(rows: readonly CompareRow[], count = 3): CompareRow[] {
  return rows
    .filter((row) => row.comparable)
    .map((row, index) => ({ row, index }))
    .sort((a, b) => rank(a.row) - rank(b.row) || a.index - b.index)
    .slice(0, count)
    .map(({ row }) => row);
}
