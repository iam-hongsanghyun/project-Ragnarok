import { GridRow, Primitive, WorkbookModel } from 'lib/types';

/**
 * Bulk value adjustment for the Forge workspace.
 *
 * Applying and reverting adjustments runs on the backend
 * (`POST /api/forge/adjust`, `/api/forge/adjust/revert`,
 * `backend/app/model/forge/helpers.py`), the same code as the MCP `adjust_values` /
 * `revert_adjustments` tools. This module keeps the types and the synchronous
 * render-time helpers the panel needs (columns, distinct values, live match count).
 *
 * An {@link Adjustment} targets one sheet, narrows its rows with zero or more
 * equality {@link AdjustFilter}s (ANDed; e.g. carrier = "gas" AND province =
 * "north"), and rescales one numeric attribute (e.g. `p_nom`) by an action:
 * multiply by a percentage, add a delta, or set an absolute value.
 *
 * The logic is pure so it is unit-tested directly; the panel in
 * `features/model/forge/AdjustQueryPanel.tsx` is the thin UI around it.
 */

export type AdjustAction = 'multiply' | 'add' | 'set';

/** Equality match on a column's (stringified) value. Blank column/value = no-op. */
export interface AdjustFilter {
  column: string;
  value: string;
}

export interface Adjustment {
  id: string;
  /** Whether this card is selected for Apply / Revert. Defaults to selected. */
  enabled?: boolean;
  sheet: string;
  filters: AdjustFilter[];
  /** Numeric attribute to change (e.g. `p_nom`). */
  attribute: string;
  action: AdjustAction;
  /** multiply: percent (100 = unchanged); add: delta; set: absolute value. */
  amount: number;
}

/**
 * Original (pre-adjustment) cell values, keyed by sheet+row+attribute. Captured
 * the *first* time a cell is changed and never overwritten, so Revert always
 * restores the original value — not the previous step. `null` = the attribute
 * was absent originally (revert removes it).
 */
export type Baseline = Record<string, Primitive | null>;

/** Union of all column keys present across the rows, sorted. */
export function columnsOf(rows: GridRow[]): string[] {
  const keys = new Set<string>();
  for (const row of rows) {
    if (row && typeof row === 'object') for (const k of Object.keys(row)) keys.add(k);
  }
  return Array.from(keys).sort();
}

/** Distinct, non-blank stringified values of `column` across the rows, sorted. */
export function uniqueValues(rows: GridRow[], column: string): string[] {
  if (!column) return [];
  const seen = new Set<string>();
  for (const row of rows) {
    const v = row?.[column];
    if (v === undefined || v === null) continue;
    const s = String(v).trim();
    if (s) seen.add(s);
  }
  return Array.from(seen).sort((a, b) => a.localeCompare(b));
}

/** Row passes when it equals every filter that has both a column and a value. */
export function rowMatches(row: GridRow, filters: AdjustFilter[]): boolean {
  return filters.every((f) => {
    if (!f.column || f.value === '' || f.value === undefined || f.value === null) return true;
    return String(row?.[f.column] ?? '').trim() === String(f.value).trim();
  });
}

/** How many rows the adjustment's filters currently match (for the UI preview). */
export function matchCount(model: WorkbookModel, sheet: string, filters: AdjustFilter[]): number {
  const rows = model[sheet] ?? [];
  return rows.reduce((n, row) => (rowMatches(row, filters) ? n + 1 : n), 0);
}
