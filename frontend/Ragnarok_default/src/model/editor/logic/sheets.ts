import { isSeriesSheet } from 'app/session/api/session';
import { WorkbookModel } from 'app/types';

export { stripSeriesSheets } from 'app/workbook/sheets';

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
