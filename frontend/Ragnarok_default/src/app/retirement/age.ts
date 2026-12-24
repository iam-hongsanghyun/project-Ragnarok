/** The age rule on the screen side: the same reading as `backend/app/retirement/age.py`, which is PyPSA's own. */

/** A blank, or text that is no number, is null. */
function stated(value: unknown): number | null {
  if (value === null || value === undefined || value === '') return null;
  const n = Number(value);
  return Number.isNaN(n) ? null : n;
}

/** Is an asset there in `year`? `build_year <= year < build_year + lifetime`; a blank build_year is the year 0, a blank lifetime has no end. */
export function existsIn(buildYear: unknown, lifetime: unknown, year: number): boolean {
  const built = stated(buildYear) ?? 0;
  return built <= year && year < built + (stated(lifetime) ?? Infinity);
}
