/**
 * Forge — numeric attribute transforms (round / ceil / floor).
 *
 * Pure, model-agnostic functions over workbook rows so they are unit-testable
 * and reusable by the Forge view. They only count; the values are written by the server.
 */
import type { GridRow } from 'app/types';

export type RoundOp = 'round' | 'ceil' | 'floor';

/** A cell as a finite number, or null when it is empty / non-numeric. */
function asFiniteNumber(value: unknown): number | null {
  if (typeof value === 'number') return Number.isFinite(value) ? value : null;
  if (typeof value === 'string' && value.trim() !== '') {
    const n = Number(value);
    return Number.isFinite(n) ? n : null;
  }
  return null;
}

/**
 * Columns whose every non-empty value parses as a finite number (so that a
 * round / ceil / floor is meaningful). `name` is always excluded. Result is
 * sorted for stable UI ordering.
 */
export function numericColumns(rows: GridRow[]): string[] {
  if (!rows.length) return [];
  const cols = new Set<string>();
  for (const row of rows) for (const key of Object.keys(row)) cols.add(key);
  cols.delete('name');

  const out: string[] = [];
  for (const col of Array.from(cols)) {
    let sawNumber = false;
    let allNumeric = true;
    for (const row of rows) {
      const raw = row[col];
      if (raw === '' || raw === null || raw === undefined) continue;
      if (asFiniteNumber(raw) === null) {
        allNumeric = false;
        break;
      }
      sawNumber = true;
    }
    if (allNumeric && sawNumber) out.push(col);
  }
  return out.sort();
}

function applyOp(value: number, op: RoundOp, decimals: number): number {
  const factor = 10 ** decimals;
  if (op === 'ceil') return Math.ceil(value * factor) / factor;
  if (op === 'floor') return Math.floor(value * factor) / factor;
  return Math.round(value * factor) / factor;
}

/**
 * How many cells of `attrs` are not at `decimals` places now, by round / ceil / floor. Empty and
 * non-numeric cells do not count. The rounding itself is the server's (`POST /api/forge/round`).
 */
export function cellsToRound(rows: GridRow[], attrs: string[], op: RoundOp, decimals: number): number {
  const d = Math.max(0, Math.trunc(decimals));
  let count = 0;
  for (const row of rows) {
    for (const attr of attrs) {
      const n = asFiniteNumber(row[attr]);
      if (n !== null && applyOp(n, op, d) !== n) count += 1;
    }
  }
  return count;
}
