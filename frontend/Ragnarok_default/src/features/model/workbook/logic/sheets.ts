import { isSeriesSheet } from 'features/core/session/api/session';
import { WorkbookModel } from 'lib/types';
import { createEmptyWorkbook, SCHEMA_SHEET } from 'lib/workbook/workbook';

/**
 * Drop the heavy time-series sheets from a model so the browser holds only the
 * small static/topology sheets. The series live in the backend session and are
 * paged into the grid on demand. Keeps `snapshots` (the time axis) and all
 * static/config sheets.
 *
 * Starts from an empty workbook so EVERY standard component sheet is always
 * present as an array — a backend-rehydrated model only carries the sheets the
 * session actually had, and consumers like MapPane do `model.lines.map(...)`
 * assuming the sheet exists.
 */
export function stripSeriesSheets(model: WorkbookModel): WorkbookModel {
  const out: WorkbookModel = createEmptyWorkbook();
  // The empty workbook is stamped as current; a model that carries no stamp (an OLD workbook the
  // server has not migrated yet) must not inherit one.
  if (!(model as Record<string, unknown>)[SCHEMA_SHEET]) delete (out as Record<string, unknown>)[SCHEMA_SHEET];
  for (const [sheet, rows] of Object.entries(model)) {
    (out as Record<string, unknown>)[sheet] = isSeriesSheet(sheet) ? [] : rows;
  }
  return out;
}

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
