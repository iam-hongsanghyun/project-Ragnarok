import { isSeriesSheet } from 'app/session/api/session';
import { WorkbookModel } from 'app/types';
import { createEmptyWorkbook, SCHEMA_SHEET } from './workbook';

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
