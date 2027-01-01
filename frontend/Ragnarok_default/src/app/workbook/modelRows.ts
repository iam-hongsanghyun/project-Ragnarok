import { isSeriesSheet } from 'app/session/api/session';
import type { GridRow, WorkbookModel } from 'app/types';

/**
 * Fill a browser model's MISSING time-series sheets from the session's copy.
 *
 * The mirror of the backend's `_model_with_session_series`, for the one export
 * that has to be assembled client-side (the PyPSA CSV folder). Static sheets
 * and any series the browser DOES hold are left untouched, so unsaved edits win.
 */
export function withSessionSeries(model: WorkbookModel, stored: WorkbookModel | null): WorkbookModel {
  if (!stored) return model;
  const out: WorkbookModel = { ...model };
  for (const [sheet, rows] of Object.entries(stored)) {
    if (!isSeriesSheet(sheet) || !Array.isArray(rows) || rows.length === 0) continue;
    const held = (out as Record<string, unknown>)[sheet];
    if (!Array.isArray(held) || held.length === 0) {
      (out as Record<string, unknown>)[sheet] = rows;
    }
  }
  return out;
}

/** Total rows across component sheets (ignoring RAGNAROK_* metadata sheets), so
 *  a workbook that parsed but carried no components can be reported as an empty
 *  import instead of a silent success. */
export function countComponentRows(model: WorkbookModel): number {
  let total = 0;
  for (const [sheet, rows] of Object.entries(model)) {
    if (sheet.startsWith('RAGNAROK_') || !Array.isArray(rows)) continue;
    total += rows.length;
  }
  return total;
}

/** The rows of a sheet; none when the model has no such sheet. */
export const rowsOf = (model: WorkbookModel, sheet: string): GridRow[] => model[sheet] ?? [];

/**
 * Distinct column keys present on the buses sheet (excluding `name`), sorted for
 * stable UI ordering. Powers the "aggregate by column" dropdown — any bus
 * attribute (custom ones like `province`/`country` included) can be grouped on.
 */
export function busColumns(rows: GridRow[]): string[] {
  const cols = new Set<string>();
  for (const row of rows) for (const key of Object.keys(row)) cols.add(key);
  cols.delete('name');
  return Array.from(cols).sort();
}
