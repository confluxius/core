/** Whether a value record names a point of its device; as a filter it narrows `point` to a string. */
export function hasPoint<T extends { point?: string | null }>(e: T): e is T & { point: string } {
  return Boolean(e.point);
}
