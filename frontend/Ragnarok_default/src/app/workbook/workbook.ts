import ExcelJS from 'exceljs';
import { PYPSA_SCHEMA_META, SHEETS, TS_SHEETS } from 'app/constants';
import {
  isInputTemporalSheet,
  normalizeSheetName,
  stripOutputStaticAttributes,
  PYPSA_COMPONENT_BY_SHEET,
} from 'app/constants/pypsa_schema';
import type { AppSettings, DateFormat } from 'app/project_settings/logic/types';
import { CustomConstraint, GridRow, Primitive, ProjectImportProvenance, ProjectRunState, RunResults, WorkbookModel } from '../types';
import { inferDateOrder, normalizeDateWithOrder } from 'app/utils/helpers';
import { APP_STATE_SHEET } from 'app/project_settings/logic/appState';
import { parseCsvText } from './csvText';
import { CARBON_LIBRARY_SHEET, isPiecewiseSheet, PATHWAY_CONFIG_SHEET, PATHWAY_PERIODS_SHEET, ROLLING_CONFIG_SHEET, SCENARIO_SHEET } from './sheetNames';

export const RESULT_META_SHEET = 'RAGNAROK_ResultMeta';
export const PLUGIN_ANALYTICS_SHEET = 'RAGNAROK_PluginAnalytics';
export const PLUGIN_CONFIGS_SHEET = 'RAGNAROK_PluginConfigs';
export const SETTINGS_SHEET = 'RAGNAROK_Settings';
export const CONSTRAINTS_SHEET = 'RAGNAROK_Constraints';
export const RUN_STATE_SHEET = 'RAGNAROK_RunState';
export const RUN_HISTORY_SHEET = 'RAGNAROK_RunHistory';
export const PROVENANCE_SHEET = 'RAGNAROK_Provenance';
/** Build plant registry (one JSON row per plant: type, spec, components) and the P2X chain registry. Both must travel with the workbook, or a plant could not be edited after a reload. */
export const PLANT_REGISTRY_SHEET = 'RAGNAROK_PLANTS';
export const P2X_REGISTRY_SHEET = 'RAGNAROK_P2X';
/** One row per composite instance (name, type, ports, size, build_year, lifetime): the user's surface for a composite; and the saved templates. */
export const COMPOSITES_SHEET = 'RAGNAROK_Composites';
export const COMPOSITE_TEMPLATES_SHEET = 'RAGNAROK_CompositeTemplates';
export const ASSUMPTIONS_SHEET = 'RAGNAROK_Assumptions';
/** One-row sheet `{ ragnarok_schema_version }` stamping the cost basis the workbook is written for. 2 = PyPSA cost
 *  semantics (`capital_cost` per modelled horizon, `overnight_cost` annuitised by PyPSA); 3 = the carbon price is an
 *  objective term (not in `marginal_cost`) and `e_sum_*` / GlobalConstraint constants are PyPSA horizon totals, with yearly
 *  budgets in `RAGNAROK_AnnualBudgets`; 4 = ramps and unit-commitment times are stated in hours / per hour in
 *  `RAGNAROK_TimeUnits` (converted with the run's weights), resolution is a visible transform (no run-time stride),
 *  Force-LP / load shedding / rolling are PyPSA's own; 5 = `fom_cost` is money per MW and year, and a run multiplies it by its
 *  length. A Ragnarok workbook
 *  without it predates that and is migrated once by the backend when it is loaded. */
export const SCHEMA_SHEET = 'RAGNAROK_Schema';
export const SCHEMA_VERSION_KEY = 'ragnarok_schema_version';
export const CURRENT_SCHEMA_VERSION = 5;

export function stampSchema(model: WorkbookModel): WorkbookModel {
  (model as any)[SCHEMA_SHEET] = [{ [SCHEMA_VERSION_KEY]: CURRENT_SCHEMA_VERSION }];
  return model;
}

/** True for a workbook that came from an OLD Ragnarok: no schema stamp, but Ragnarok's own RAGNAROK_* config
 *  sheets. A plain PyPSA workbook (no RAGNAROK_* sheet) is already on PyPSA's semantics and is not migrated. */
export function needsCostBasisMigration(model: WorkbookModel): boolean {
  const m = model as unknown as Record<string, unknown>;
  const stamp = m[SCHEMA_SHEET];
  if (Array.isArray(stamp) && stamp.length > 0) return false;
  return Object.entries(m).some(([key, rows]) => key.startsWith('RAGNAROK_') && key !== SCHEMA_SHEET && Array.isArray(rows) && rows.length > 0);
}

// Backend-only human-readable landing sheet in exported workbooks. Carries no
// data the parser needs, so it's skipped on import (never absorbed as a model
// sheet). The frontend never writes it.
export const SUMMARY_SHEET = 'RAGNAROK_Summary';
// The backend embeds the complete run bundle as chunked JSON here for a lossless
// re-import. The frontend parser ignores it (import goes through the backend).
export const BUNDLE_SHEET = 'RAGNAROK_Bundle';

export function normalizeCell(value: unknown): Primitive {
  if (value === undefined || value === null) return null;
  if (typeof value === 'number' || typeof value === 'boolean' || typeof value === 'string') return value;
  // ExcelJS returns UTC Date instances for date-formatted cells (wall-clock,
  // independent of the host time zone). Emit ISO-`T` directly from UTC parts
  // rounded to the nearest second to absorb float ms noise.
  if (value instanceof Date) {
    return isoFromUtcDate(value);
  }
  if (typeof value === 'object') {
    const obj = value as Record<string, unknown>;
    if ('result' in obj) return normalizeCell(obj.result);
    if (Array.isArray(obj.richText)) {
      return obj.richText.map((part) => String((part as { text?: unknown })?.text ?? '')).join('');
    }
    if (typeof obj.text === 'string') return obj.text;
    if ('error' in obj) return null;
  }
  return String(value);
}

// Excel hard-limits any single cell to 32,767 characters. Long JSON payloads
// (results, plugin data, run history) are split into chunks written across
// multiple rows (with a `part` index) and reassembled in order on import.
const MAX_CELL_CHARS = 30000;

function chunkText(text: string): string[] {
  if (text.length <= MAX_CELL_CHARS) return [text];
  const parts: string[] = [];
  for (let i = 0; i < text.length; i += MAX_CELL_CHARS) parts.push(text.slice(i, i + MAX_CELL_CHARS));
  return parts;
}

// Central temporal normalisation/export config.
const TEMPORAL_CONFIG = {
  snapshotColumn: 'snapshot',
  periodColumn: 'period',
  defaultTimeSuffix: 'T00:00:00',
} as const;
const SNAPSHOT_COL = TEMPORAL_CONFIG.snapshotColumn;
const PERIOD_COL = TEMPORAL_CONFIG.periodColumn;

function normalizeSnapshotIso(raw: string, order: DateFormat): string {
  const iso = normalizeDateWithOrder(raw, order);
  return /^\d{4}-\d{2}-\d{2}$/.test(iso)
    ? `${iso}${TEMPORAL_CONFIG.defaultTimeSuffix}`
    : iso;
}

/**
 * True iff ANY row in the set carries a ``snapshot`` column. We do not look
 * only at the first row — a malformed plugin sheet might have an empty first
 * row but still be temporal. Detection is by column existence only (no
 * heuristic name list); the canonical PyPSA index name is ``snapshot``.
 */
export function hasSnapshotColumn(rows: GridRow[] | undefined): boolean {
  if (!rows || rows.length === 0) return false;
  for (const row of rows) {
    if (SNAPSHOT_COL in row) return true;
  }
  return false;
}

/**
 * Pin ``period`` (when present) then ``snapshot`` as the leading columns so
 * SheetJS / Excel column order is stable and PyPSA-conventional across input
 * and output sheets.
 */
export function orderTemporalRow(row: GridRow): GridRow {
  const ordered: GridRow = {};
  if (row[PERIOD_COL] !== undefined && row[PERIOD_COL] !== null && row[PERIOD_COL] !== '') {
    ordered[PERIOD_COL] = row[PERIOD_COL];
  }
  if (SNAPSHOT_COL in row) {
    ordered[SNAPSHOT_COL] = row[SNAPSHOT_COL];
  }
  for (const [key, value] of Object.entries(row)) {
    if (key === PERIOD_COL || key === SNAPSHOT_COL) continue;
    ordered[key] = value;
  }
  return ordered;
}

/**
 * Canonicalise a temporal sheet to the PyPSA shape: ISO-8601 (`T`-separated)
 * ``snapshot`` values, with ``period?`` then ``snapshot`` as the leading
 * columns. Sheets without a ``snapshot`` column (every static sheet) are
 * returned unchanged.
 *
 * Accepts any plausible source type for the ``snapshot`` value (string from
 * SheetJS-with-raw:false, JavaScript Date from raw cells of type 'd', or an
 * Excel serial number) and emits an ISO-`T` string regardless.
 */
// A snapshot already in the canonical `YYYY-MM-DDTHH:MM:SS` form needs no
// reparsing — a cheap regex test lets us skip normalizeDateToIso entirely.
const CANONICAL_SNAPSHOT_RE = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$/;

/** True when a row's keys are ALREADY in the order orderTemporalRow produces
 *  (period — if present & non-empty — then snapshot, then the rest), so
 *  reordering would be a no-op. An empty `period` key would be dropped by
 *  orderTemporalRow, so that case is reported as not-yet-canonical. */
function isTemporalRowOrdered(row: GridRow): boolean {
  const periodKeyPresent = PERIOD_COL in row;
  const periodActive =
    periodKeyPresent && row[PERIOD_COL] !== undefined && row[PERIOD_COL] !== null && row[PERIOD_COL] !== '';
  if (periodKeyPresent && !periodActive) return false; // empty period would be dropped
  const keys = Object.keys(row);
  let idx = 0;
  if (periodActive) {
    if (keys[idx] !== PERIOD_COL) return false;
    idx += 1;
  }
  if (SNAPSHOT_COL in row && keys[idx] !== SNAPSHOT_COL) return false;
  return true;
}

/**
 * Canonicalise the snapshot column + key order of temporal rows.
 *
 * Performance: a full-year sheet is 8760 rows × many columns, and a plugin
 * hand-off or re-import almost always arrives ALREADY canonical (ISO-`T`,
 * `snapshot` leading). So this fast-paths the no-op case: a row whose snapshot
 * is already canonical AND whose keys are already ordered is reused untouched
 * (no `{...row}` clone, no `orderTemporalRow` allocation), and when NO row
 * changed the original array reference is returned. Only rows that actually
 * need fixing are rebuilt — which is what stops the main-thread freeze on
 * large-model load.
 *
 * Labels that cannot be read without a guess throw (`inferDateOrder`). With
 * `keepUnread` they stay as they are written: for a model that is already in
 * the session, and for an export, where the user's rows must not be lost.
 */
export function canonicalizeTemporalRows(rows: GridRow[], fmt: DateFormat, sheet = '', keepUnread = false): GridRow[] {
  if (!hasSnapshotColumn(rows)) return rows;
  let changed = false;
  // Day/month order is decided ONCE per column (not per cell), so a column of
  // `01/02/2024`, `13/02/2024` is read consistently as dmy.
  const pending: string[] = [];
  for (const row of rows) {
    const v: unknown = row[SNAPSHOT_COL];
    if (typeof v === 'string' && !CANONICAL_SNAPSHOT_RE.test(v)) pending.push(v);
  }
  let order = fmt;
  let unread = false;
  if (pending.length > 0) {
    try {
      order = inferDateOrder(pending, fmt, sheet ? `${sheet}.${SNAPSHOT_COL}` : SNAPSHOT_COL);
    } catch (error) {
      if (!keepUnread) throw error;
      unread = true;
    }
  }
  const out = rows.map((row) => {
    const v: unknown = row[SNAPSHOT_COL];
    let canonical: Primitive;
    if (typeof v === 'string') {
      canonical = CANONICAL_SNAPSHOT_RE.test(v) || (unread && !/^\d{4}-/.test(v)) ? v : normalizeSnapshotIso(v, order);
    } else if (v instanceof Date) {
      canonical = isoFromDate(v);
    } else {
      // Numbers are NEVER reinterpreted as Excel serials here: an integer
      // snapshot axis (0, 1, 2, ...) must stay an integer. Real Excel date
      // cells are converted to ISO strings at parse time (`isoizeDateCells`).
      canonical = v as Primitive;
    }
    if (canonical === v && isTemporalRowOrdered(row)) return row; // already canonical — reuse
    changed = true;
    return orderTemporalRow({ ...row, [SNAPSHOT_COL]: canonical });
  });
  return changed ? out : rows;
}

function pad2(n: number): string {
  return n < 10 ? `0${n}` : String(n);
}

function isoFromDate(d: Date): string {
  return (
    `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}` +
    `T${pad2(d.getHours())}:${pad2(d.getMinutes())}:${pad2(d.getSeconds())}`
  );
}

function isoFromUtcDate(d: Date): string {
  const rounded = new Date(Math.round(d.getTime() / 1000) * 1000);
  return (
    `${rounded.getUTCFullYear()}-${pad2(rounded.getUTCMonth() + 1)}-${pad2(rounded.getUTCDate())}` +
    `T${pad2(rounded.getUTCHours())}:${pad2(rounded.getUTCMinutes())}:${pad2(rounded.getUTCSeconds())}`
  );
}

/**
 * Convert an Excel date serial (days since 1899-12-30, or 1904-01-01 for a
 * date1904 workbook; fractional = time-of-day) to a wall-clock ISO string
 * `YYYY-MM-DDTHH:MM:SS`. Pure UTC arithmetic: an Excel serial carries no zone,
 * so the browser's zone (and its DST transitions or historical LMT offsets)
 * must never enter. Rounded to the nearest second to absorb float error.
 */
export function excelSerialToIso(serial: number, date1904 = false): string | null {
  if (!Number.isFinite(serial) || serial < 0) return null;
  const epoch = date1904 ? Date.UTC(1904, 0, 1) : Date.UTC(1899, 11, 30);
  const d = new Date(epoch + Math.round(serial * 86400) * 1000);
  return (
    `${d.getUTCFullYear()}-${pad2(d.getUTCMonth() + 1)}-${pad2(d.getUTCDate())}` +
    `T${pad2(d.getUTCHours())}:${pad2(d.getUTCMinutes())}:${pad2(d.getUTCSeconds())}`
  );
}

/** Read an xlsx buffer with ExcelJS (date cells arrive as wall-clock UTC Dates). */
async function readWorkbookRaw(arrayBuffer: ArrayBuffer): Promise<ExcelJS.Workbook> {
  const wb = new ExcelJS.Workbook();
  await wb.xlsx.load(arrayBuffer);
  return wb;
}

/** Serialise an ExcelJS workbook into an exact-length ArrayBuffer. */
export async function writeWorkbookToArrayBuffer(workbook: ExcelJS.Workbook): Promise<ArrayBuffer> {
  const raw = await workbook.xlsx.writeBuffer();
  const u8 = new Uint8Array(raw as ArrayBufferLike);
  const copy = new Uint8Array(u8.byteLength);
  copy.set(u8);
  return copy.buffer;
}

/** Read an ExcelJS worksheet into plain `{ [header]: Primitive }` rows (with `null` for blanks). */
export function worksheetToRows(ws: ExcelJS.Worksheet): Record<string, Primitive>[] {
  const headerRow = ws.getRow(1);
  const headers: Array<[number, string]> = [];
  headerRow.eachCell({ includeEmpty: false }, (cell, colNumber) => {
    const label = normalizeCell(cell.value);
    if (label !== null && String(label).trim() !== '') {
      headers.push([colNumber, String(label)]);
    }
  });
  if (headers.length === 0) return [];

  const rows: Record<string, Primitive>[] = [];
  for (let r = 2; r <= ws.rowCount; r += 1) {
    const row = ws.getRow(r);
    let anyValue = false;
    const obj: Record<string, Primitive> = {};
    for (const [colNumber, key] of headers) {
      const val = normalizeCell(row.getCell(colNumber).value);
      if (val !== null && val !== '') anyValue = true;
      obj[key] = val;
    }
    if (anyValue) rows.push(obj);
  }
  return rows;
}

/** Append a sheet from row objects to an ExcelJS workbook. */
export function appendJsonSheet(
  workbook: ExcelJS.Workbook,
  sheetName: string,
  rows: ReadonlyArray<Record<string, unknown>>,
  explicitHeader?: readonly string[],
): ExcelJS.Worksheet {
  const ws = workbook.addWorksheet(sheetName);
  let headers: string[];
  if (explicitHeader && explicitHeader.length > 0) {
    headers = [...explicitHeader];
  } else {
    const seen = new Set<string>();
    rows.forEach((row) => Object.keys(row).forEach((k) => seen.add(k)));
    headers = Array.from(seen);
  }
  if (headers.length === 0) return ws;
  ws.addRow(headers);
  rows.forEach((row) => {
    ws.addRow(headers.map((h) => (row[h] === undefined ? null : row[h])));
  });
  return ws;
}

/** Back-compat alias: every temporal sheet (input, output, or `snapshots`) is
 *  canonicalised by the same `snapshot`-gated transform. */
export const prepareTemporalRowsForExport = (rows: GridRow[], fmt: DateFormat): GridRow[] => canonicalizeTemporalRows(rows, fmt, '', true);

/** Stable temporal column header for Excel export (`period?`, `snapshot`, then data cols). */
export function temporalHeader(rows: GridRow[]): string[] {
  if (!rows.length) return [];
  const ordered = new Set<string>();
  rows.forEach((row) => Object.keys(row).forEach((key) => ordered.add(key)));
  const keys = Array.from(ordered);
  const rest = keys.filter((key) => key !== PERIOD_COL && key !== SNAPSHOT_COL);
  const header: string[] = [];
  if (keys.includes(PERIOD_COL)) header.push(PERIOD_COL);
  if (keys.includes(SNAPSHOT_COL)) header.push(SNAPSHOT_COL);
  return [...header, ...rest];
}

function temporalSheetRowsForExport(_sheet: string, rows: GridRow[], fmt: DateFormat): GridRow[] {
  // Self-gated: rows without a `snapshot` column (static sheets) pass through
  // untouched. Temporal sheets get ISO-`T` snapshot values and `period?` /
  // `snapshot` leading columns. No heuristic label-column fallback — by the
  // time data reaches export, every temporal sheet has been canonicalised at
  // the entry boundary (model load / project import / plugin / backend).
  return prepareTemporalRowsForExport(rows, fmt);
}

function appendTemporalSheet(workbook: ExcelJS.Workbook, sheetName: string, rows: GridRow[]): void {
  const header = temporalHeader(rows);
  appendJsonSheet(workbook, sheetName, rows, header.length > 0 ? header : undefined);
}

/**
 * Canonicalise every temporal dataset in a sheet-map IN PLACE: ISO-`T`
 * ``snapshot`` values and ``period?``, ``snapshot``, …rest column order. Each
 * sheet self-gates on the presence of a ``snapshot`` column, so static sheets
 * pass through untouched and no schema lookup is required. Idempotent.
 *
 * Applied at every boundary where temporal data enters the frontend — model
 * load, project import, plugin-produced file, backend run result, CSV import —
 * so the in-memory representation is uniformly canonical before display,
 * derivation, the backend POST, or an export.
 */
export function canonicalizeTemporalSheets(
  sheets: Record<string, GridRow[] | undefined>,
  fmt: DateFormat,
  keepUnread = false,
): void {
  for (const sheet of Object.keys(sheets)) {
    const rows = sheets[sheet];
    if (!hasSnapshotColumn(rows)) continue;
    sheets[sheet] = canonicalizeTemporalRows(rows as GridRow[], fmt, sheet, keepUnread);
  }
}

/** Canonicalise backend/imported output time-series (`outputs.series`) in place. */
export function canonicalizeOutputSeries(
  series: Record<string, GridRow[]>,
  fmt: DateFormat,
): void {
  canonicalizeTemporalSheets(series, fmt, true);
}

/** The date format of the settings a file brings with it, or null: its dates are read with its own format, as on the server. */
function dateFormatOfFile(model: WorkbookModel): DateFormat | null {
  const rows = (model as unknown as Record<string, GridRow[] | undefined>)[APP_STATE_SHEET];
  if (!Array.isArray(rows)) return null;
  const text = rows
    .filter((r) => r.key === 'project_ragnarok_settings')
    .sort((a, b) => Number(a.part ?? 0) - Number(b.part ?? 0))
    .map((r) => String(r.value ?? ''))
    .join('');
  try {
    return (JSON.parse(text || '{}') as { dateFormat?: DateFormat }).dateFormat ?? null;
  } catch {
    return null;
  }
}

/**
 * Canonicalise every temporal sheet of a workbook model in place: ISO-`T`
 * ``snapshot`` values + ``period?``/``snapshot`` leading column order. A sheet
 * is considered temporal iff it carries a ``snapshot`` column. Sheets without
 * one are NEVER mutated — we do not invent a snapshot index. No schema lookup,
 * no input/output gate: any in-memory sheet-map (raw model, plugin preview,
 * backend output series) flows through the same transform.
 */
export function normalizeInputDatesToIso(model: WorkbookModel, fmt: DateFormat, keepUnread = false): void {
  canonicalizeTemporalSheets(model as unknown as Record<string, GridRow[] | undefined>, dateFormatOfFile(model) ?? fmt, keepUnread);
}

/**
 * Standard PyPSA component sheets the UI references directly
 * (`model.buses`, `model.generators`, …). This is a STRUCTURAL SAFETY
 * NET, not a schema source — the live PyPSA schema from the backend
 * remains the only authority for each sheet's attributes, columns,
 * ordering, defaults, and validation. This list exists purely so that
 * a freshly-created model always has an array (never `undefined`) for
 * each universal component, even in the brief window before the boot
 * schema is applied or if a model is built from an unexpectedly-empty
 * schema. Without it, every `model.<sheet>.map()` in the views throws.
 */
export const CORE_COMPONENT_SHEETS: readonly string[] = [
  'buses',
  'carriers',
  'generators',
  'loads',
  'lines',
  'links',
  'transformers',
  'storage_units',
  'stores',
  'global_constraints',
  'shunt_impedances',
  'shapes',
  'sub_networks',
  'snapshots',
];

export function createEmptyWorkbook(): WorkbookModel {
  // Core sheets first (always present), then whatever the live schema
  // declares (which normally is a superset). Spreading SHEETS last means
  // the schema-driven set wins when both define a sheet, but the core
  // floor guarantees the universal components exist regardless of schema
  // load timing.
  const core = Object.fromEntries(CORE_COMPONENT_SHEETS.map((s) => [s, []]));
  const base = Object.fromEntries(SHEETS.map((s) => [s, []]));
  const ts = Object.fromEntries(TS_SHEETS.map((s) => [s, []]));
  return {
    ...core,
    ...base,
    ...ts,
    [PATHWAY_CONFIG_SHEET]: [],
    [PATHWAY_PERIODS_SHEET]: [],
    [ROLLING_CONFIG_SHEET]: [],
    [SCENARIO_SHEET]: [],
    [CARBON_LIBRARY_SHEET]: [],
    [SCHEMA_SHEET]: [{ [SCHEMA_VERSION_KEY]: CURRENT_SCHEMA_VERSION }],
  } as WorkbookModel;
}

export function parseSheets(workbook: ExcelJS.Workbook): WorkbookModel {
  const model = createEmptyWorkbook();
  // A parsed file carries ITS OWN stamp (or none): never inherit the empty workbook's.
  delete (model as any)[SCHEMA_SHEET];
  workbook.worksheets.forEach((ws) => {
    const canonical = normalizeSheetName(ws.name);
    (model as any)[canonical] = worksheetToRows(ws);
  });
  return model;
}

export function parseWorkbook(file: File): Promise<WorkbookModel> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = (event) => {
      const arrayBuffer = event.target?.result;
      if (!(arrayBuffer instanceof ArrayBuffer)) {
        reject(new Error('Could not read workbook.'));
        return;
      }
      readWorkbookRaw(arrayBuffer)
        .then((wb) => resolve(parseSheets(wb)))
        .catch((error) => reject(error instanceof Error ? error : new Error('Workbook import failed.')));
    };
    reader.onerror = () => reject(new Error('Workbook import failed.'));
    reader.readAsArrayBuffer(file);
  });
}

/** Filter rows that are effectively empty (no `name`, or every cell blank). */
function nonEmptyRows(rows: GridRow[]): GridRow[] {
  return rows.filter((r) => {
    const nameRaw = r['name'];
    const name = typeof nameRaw === 'string' ? nameRaw.trim() : nameRaw;
    if (name !== undefined && name !== null && name !== '') return true;
    // No name — keep only if some other cell has a non-empty value (e.g. snapshots
    // sheet uses `snapshot` column instead of `name`).
    return Object.values(r).some((v) => v !== null && v !== undefined && v !== '');
  });
}

export function buildWorkbook(model: WorkbookModel, dateFormat: DateFormat = 'auto'): ExcelJS.Workbook {
  const workbook = new ExcelJS.Workbook();
  SHEETS.forEach((sheet) => {
    const raw = nonEmptyRows((model[sheet] ?? []).map((row) => stripOutputStaticAttributes(sheet, row)));
    if (raw.length === 0) return;   // skip empty sheets entirely; PyPSA will treat them as absent
    const rows = temporalSheetRowsForExport(sheet, raw, dateFormat);
    appendJsonSheet(workbook, sheet, rows);
  });

  [...TS_SHEETS, ...Object.keys(model).filter((sheet) => isInputTemporalSheet(sheet) && !TS_SHEETS.includes(sheet))].forEach((sheet) => {
    const rows = (model as any)[sheet] as GridRow[] | undefined;
    if (!rows || rows.length === 0) return;
    const prepared = prepareTemporalRowsForExport(rows, dateFormat);
    appendTemporalSheet(workbook, sheet, prepared);
  });
  appendPiecewiseSheets(workbook, model);
  const writtenRagnarok = new Set<string>();
  [PATHWAY_CONFIG_SHEET, PATHWAY_PERIODS_SHEET, ROLLING_CONFIG_SHEET, SCENARIO_SHEET, CARBON_LIBRARY_SHEET, PLANT_REGISTRY_SHEET, P2X_REGISTRY_SHEET, COMPOSITES_SHEET, COMPOSITE_TEMPLATES_SHEET, ASSUMPTIONS_SHEET, SCHEMA_SHEET].forEach((sheet) => {
    const rows = (model as any)[sheet] as GridRow[] | undefined;
    if (!rows || rows.length === 0) return;
    appendJsonSheet(workbook, sheet, rows);
    writtenRagnarok.add(sheet);
  });
  Object.keys(model)
    .filter((sheet) => sheet.startsWith('RAGNAROK_') && !writtenRagnarok.has(sheet) && !isProjectMetadataSheet(sheet) && !isInputTemporalSheet(sheet) && !isPiecewiseSheet(sheet) && sheet !== APP_STATE_SHEET && sheet !== 'RAGNAROK_RunSettings')
    .forEach((sheet) => {
      const rows = (model as any)[sheet] as GridRow[] | undefined;
      if (!rows || rows.length === 0) return;
      appendJsonSheet(workbook, sheet, rows);
    });
  return workbook;
}

/** `<list>-<attr>-pw` piecewise-curve sheets (long form, one row per breakpoint) — P10/P40. */
function appendPiecewiseSheets(workbook: ExcelJS.Workbook, model: WorkbookModel): void {
  Object.keys(model)
    .filter(isPiecewiseSheet)
    .forEach((sheet) => {
      const rows = (model as any)[sheet] as GridRow[] | undefined;
      if (!rows || rows.length === 0) return;
      appendJsonSheet(workbook, sheet, rows);
    });
}

export async function workbookToArrayBuffer(model: WorkbookModel, dateFormat: DateFormat = 'auto'): Promise<ArrayBuffer> {
  return writeWorkbookToArrayBuffer(buildWorkbook(model, dateFormat));
}

/**
 * Parse a CSV (or TSV) file into GridRow[] for use as a time-series sheet.
 *
 * Expected shape:
 *   Column 0  — snapshot label (ISO string, e.g. "2019-01-01T00:00:00")
 *   Columns 1+ — component names → numeric values
 *
 * SheetJS auto-detects comma vs tab delimiter.  BOM-prefixed files are handled
 * transparently.  All numeric cells are cast to `number`; the label column is
 * kept as `string`.  Unparseable numeric cells become `null`.
 */
export function parseDelimitedTextToGridRows(text: string): GridRow[] {
  // Own RFC-4180 reader: every cell stays the literal text of the file. Going
  // through SheetJS would sniff date-looking strings into local-zone Dates.
  const table = parseCsvText(text);
  if (table.length === 0) return [];
  const header = table[0].map((h, i) => (h.trim() !== '' ? h.trim() : `col${i}`));
  return table.slice(1).map((cells) => {
    const entries = header.map((key, i): [string, Primitive] => {
      const v = cells[i] ?? '';
      if (i === 0) return [key, v]; // snapshot label: keep as written
      const n = v.trim() === '' ? NaN : Number(v.trim());
      return [key, Number.isFinite(n) ? n : null];
    });
    return Object.fromEntries(entries) as GridRow;
  });
}

export async function parseCsvToGridRows(file: File): Promise<GridRow[]> {
  return parseDelimitedTextToGridRows(await file.text());
}

// ─────────────────────────────────────────────────────────────────────────────
//  Project export / import — full input + output round-trip
// ─────────────────────────────────────────────────────────────────────────────
//
//  Export Project writes a PyPSA-native workbook that contains:
//    • Every input static sheet, with each row enriched by the matching solved
//      output static attributes (e.g. `p_nom_opt`) from `results.outputs.static`.
//    • Every input time-series sheet from the model.
//    • Every output time-series sheet from `results.outputs.series`
//      (e.g. `generators-p`, `buses-marginal_price`).
//
//  Import Project reverses this: it splits each component sheet's columns by
//  the schema's input/output classification, dropping the output static
//  columns back into `results.outputs.static[<list>][<comp>][<attr>]` and
//  feeding the input columns into the workbook model. Output time-series
//  sheets (`<list>-<output_attr>`) flow into `results.outputs.series`.

export type ProjectOutputs = NonNullable<RunResults['outputs']>;
export interface ProjectMetadata {
  narrative?: RunResults['narrative'];
  co2Shadow?: RunResults['co2Shadow'];
  pluginAnalytics?: RunResults['pluginAnalytics'];
  /** Per-plugin user config (the form values entered in each installed
   *  plugin's panel). Round-trips through Export Project / Import Project
   *  so a shared workbook reproduces the plugin state, not just the inputs
   *  / outputs. Keyed by plugin id. */
  pluginConfigs?: Record<string, Record<string, unknown>>;
  runMeta?: RunResults['runMeta'];
  pathway?: RunResults['pathway'];
  rolling?: RunResults['rolling'];
  settings?: AppSettings;
  constraints?: CustomConstraint[];
  runState?: ProjectRunState;
  provenance?: ProjectImportProvenance;
}

const EMPTY_OUTPUTS: ProjectOutputs = { static: {}, series: {} };
const EMPTY_METADATA: ProjectMetadata = {};

function isProjectMetadataSheet(sheetName: string): boolean {
  return [
    RESULT_META_SHEET,
    PLUGIN_ANALYTICS_SHEET,
    PLUGIN_CONFIGS_SHEET,
    SETTINGS_SHEET,
    CONSTRAINTS_SHEET,
    RUN_STATE_SHEET,
    RUN_HISTORY_SHEET,
    PROVENANCE_SHEET,
    BUNDLE_SHEET,
    SUMMARY_SHEET,
  ].includes(sheetName);
}

/** Schema-driven set of output static attributes per component sheet. */
function outputStaticAttrSet(sheet: string): Set<string> {
  const comp = PYPSA_COMPONENT_BY_SHEET[sheet];
  if (!comp) return new Set();
  return new Set(
    comp.attributes
      .filter((a) => a.status === 'output' && a.storage === 'static')
      .map((a) => a.attribute),
  );
}

/** Hourly results a module adds to a PyPSA component: r = operating reserve held (MW), r2, r3, ... that of further products, r_flex, r2_flex, ... that of flexible demand. Same as MODULE_SERIES in pypsa_schema.py. */
const MODULE_OUTPUT_SERIES: Record<string, RegExp> = { generators: /^r\d*(_flex)?$/, storage_units: /^r\d*$/, links: /^(r\d*_(flex|plant)|config_(mw|on|switch)_\d+|config_mw)$/ };
const isModuleOutputSeries = (sheet: string, attr: string) => MODULE_OUTPUT_SERIES[sheet]?.test(attr) ?? false;

/** Set of output series attributes per component sheet. */
function outputSeriesAttrSet(sheet: string): Set<string> {
  const comp = PYPSA_COMPONENT_BY_SHEET[sheet];
  if (!comp) return new Set();
  return new Set([
    ...comp.attributes
      .filter((a) => a.status === 'output' && a.storage !== 'static')
      .map((a) => a.attribute),
  ]);
}

export function buildProjectWorkbook(
  model: WorkbookModel,
  outputs: ProjectOutputs = EMPTY_OUTPUTS,
  metadata: ProjectMetadata = EMPTY_METADATA,
): ExcelJS.Workbook {
  const workbook = new ExcelJS.Workbook();
  const dateFormat = metadata.settings?.dateFormat ?? 'auto';

  // ── Static component sheets: input columns + output columns merged ────
  SHEETS.forEach((sheet) => {
    const inputRows = (model[sheet] ?? []).map((r) => stripOutputStaticAttributes(sheet, r));
    const outputStaticForSheet = outputs.static[sheet] ?? {};
    const merged: GridRow[] = inputRows.map((row) => {
      const name = typeof row.name === 'string' ? row.name : String(row.name ?? '');
      const outAttrs = outputStaticForSheet[name];
      return outAttrs ? { ...row, ...outAttrs } : row;
    });
    // Add rows that exist in outputs but not in the input model (rare, e.g.
    // load-shedding generators auto-added by the backend).
    const inputNames = new Set(inputRows.map((r) => String(r.name ?? '')));
    Object.entries(outputStaticForSheet).forEach(([compName, attrs]) => {
      if (!inputNames.has(compName)) {
        merged.push({ name: compName, ...attrs });
      }
    });
    const rows = temporalSheetRowsForExport(sheet, nonEmptyRows(merged), dateFormat);
    if (rows.length === 0) return;
    appendJsonSheet(workbook, sheet, rows);
  });

  // ── Input time-series sheets ─────────────────────────────────────────
  const inputTsKeys = [
    ...TS_SHEETS,
    ...Object.keys(model).filter((s) => isInputTemporalSheet(s) && !TS_SHEETS.includes(s)),
  ];
  inputTsKeys.forEach((sheet) => {
    const rows = (model as any)[sheet] as GridRow[] | undefined;
    if (!rows || rows.length === 0) return;
    const prepared = prepareTemporalRowsForExport(rows, dateFormat);
    appendTemporalSheet(workbook, sheet, prepared);
  });
  appendPiecewiseSheets(workbook, model);

  // ── Output time-series sheets ────────────────────────────────────────
  Object.entries(outputs.series).forEach(([sheet, rows]) => {
    if (!rows || rows.length === 0) return;
    const prepared = prepareTemporalRowsForExport(rows, dateFormat);
    appendTemporalSheet(workbook, sheet, prepared);
  });

  const writtenProjectRagnarok = new Set<string>();
  [PATHWAY_CONFIG_SHEET, PATHWAY_PERIODS_SHEET, ROLLING_CONFIG_SHEET, SCENARIO_SHEET, CARBON_LIBRARY_SHEET, PLANT_REGISTRY_SHEET, P2X_REGISTRY_SHEET, COMPOSITES_SHEET, COMPOSITE_TEMPLATES_SHEET, ASSUMPTIONS_SHEET, SCHEMA_SHEET].forEach((sheet) => {
    const rows = (model as any)[sheet] as GridRow[] | undefined;
    if (!rows || rows.length === 0) return;
    appendJsonSheet(workbook, sheet, rows);
    writtenProjectRagnarok.add(sheet);
  });
  Object.keys(model)
    .filter((sheet) => sheet.startsWith('RAGNAROK_') && !writtenProjectRagnarok.has(sheet) && !isProjectMetadataSheet(sheet) && !isInputTemporalSheet(sheet) && !isPiecewiseSheet(sheet) && sheet !== APP_STATE_SHEET && sheet !== 'RAGNAROK_RunSettings')
    .forEach((sheet) => {
      const rows = (model as any)[sheet] as GridRow[] | undefined;
      if (!rows || rows.length === 0) return;
      appendJsonSheet(workbook, sheet, rows);
    });

  const resultMetaEntries: Array<[string, unknown]> = [];
  if (metadata.runMeta) resultMetaEntries.push(['runMeta', metadata.runMeta]);
  if (metadata.pathway) resultMetaEntries.push(['pathway', metadata.pathway]);
  if (metadata.rolling) resultMetaEntries.push(['rolling', metadata.rolling]);
  if (metadata.co2Shadow) resultMetaEntries.push(['co2Shadow', metadata.co2Shadow]);
  if (metadata.narrative) resultMetaEntries.push(['narrative', metadata.narrative]);
  const resultMetaRows: GridRow[] = [];
  resultMetaEntries.forEach(([key, value]) => {
    chunkText(JSON.stringify(value)).forEach((chunk, part) => resultMetaRows.push({ key, part, json: chunk }));
  });
  if (resultMetaRows.length > 0) {
    appendJsonSheet(workbook, RESULT_META_SHEET, resultMetaRows);
  }

  const pluginRows: GridRow[] = [];
  Object.entries(metadata.pluginAnalytics ?? {}).forEach(([moduleId, entry]) => {
    const fields: Array<[string, string]> = [
      ['ui', JSON.stringify(entry.ui ?? {})],
      ['data', JSON.stringify(entry.data ?? {})],
    ];
    fields.forEach(([field, value]) => {
      chunkText(value).forEach((chunk, part) =>
        pluginRows.push({ moduleId, name: entry.name, field, part, value: chunk }),
      );
    });
  });
  if (pluginRows.length > 0) {
    appendJsonSheet(workbook, PLUGIN_ANALYTICS_SHEET, pluginRows);
  }

  // ── Plugin configs ─────────────────────────────────────────────────────
  // Per-plugin user form values. Chunked the same way as PluginAnalytics so
  // a long config payload doesn't hit Excel's 32 767-char cell limit.
  const pluginConfigRows: GridRow[] = [];
  Object.entries(metadata.pluginConfigs ?? {}).forEach(([moduleId, config]) => {
    if (!config || typeof config !== 'object') return;
    chunkText(JSON.stringify(config)).forEach((chunk, part) =>
      pluginConfigRows.push({ moduleId, part, json: chunk }),
    );
  });
  if (pluginConfigRows.length > 0) {
    appendJsonSheet(workbook, PLUGIN_CONFIGS_SHEET, pluginConfigRows);
  }

  if (metadata.settings) {
    const settingsRows: GridRow[] = Object.entries(metadata.settings).map(([key, value]) => ({ key, value }));
    appendJsonSheet(workbook, SETTINGS_SHEET, settingsRows);
  }

  if (metadata.constraints && metadata.constraints.length > 0) {
    appendJsonSheet(workbook, CONSTRAINTS_SHEET, metadata.constraints as unknown as Record<string, unknown>[]);
  }

  if (metadata.runState) {
    const runStateRows: GridRow[] = Object.entries(metadata.runState).map(([key, value]) => ({ key, value }));
    appendJsonSheet(workbook, RUN_STATE_SHEET, runStateRows);
  }

  // Run history is intentionally not exported: each entry's full RunResults is
  // large and redundant for re-analysis/re-run. The current run's analysis is
  // rebuilt from the exported `outputs` sheets on import, and a fresh
  // single-entry history is synthesized there.

  if (metadata.provenance) {
    const provenanceRows: GridRow[] = Object.entries(metadata.provenance).map(([key, value]) => ({ key, value }));
    appendJsonSheet(workbook, PROVENANCE_SHEET, provenanceRows);
  }

  return workbook;
}

/**
 * Parse a project workbook back into `{ model, outputs }`. Output static
 * columns inside component sheets are split out into `outputs.static`;
 * `<list>-<output_attr>` sheets are routed to `outputs.series`.
 */
export async function parseProjectWorkbook(
  arrayBuffer: ArrayBuffer,
): Promise<{ model: WorkbookModel; outputs: ProjectOutputs; metadata: ProjectMetadata }> {
  const wb = await readWorkbookRaw(arrayBuffer);
  const model = createEmptyWorkbook();
  delete (model as any)[SCHEMA_SHEET]; // the file's own stamp, or none: never the empty workbook's
  const outputs: ProjectOutputs = { static: {}, series: {} };
  const metadata: ProjectMetadata = {};

  wb.worksheets.forEach((ws) => {
    const sheetName = ws.name;
    const canonical = normalizeSheetName(sheetName);
    const rawRows = worksheetToRows(ws);

    if (sheetName === RESULT_META_SHEET) {
      const byKey: Record<string, string[]> = {};
      rawRows.forEach((row) => {
        const key = String(row.key ?? '').trim();
        if (!key || typeof row.json !== 'string') return;
        if (!byKey[key]) byKey[key] = [];
        byKey[key][Number(row.part ?? 0)] = row.json;
      });
      Object.entries(byKey).forEach(([key, parts]) => {
        const json = parts.join('');
        if (!json.trim()) return;
        try {
          const parsed = JSON.parse(json);
          if (key === 'runMeta') metadata.runMeta = parsed;
          else if (key === 'pathway') metadata.pathway = parsed;
          else if (key === 'rolling') metadata.rolling = parsed;
          else if (key === 'co2Shadow') metadata.co2Shadow = parsed;
          else if (key === 'narrative') metadata.narrative = parsed;
        } catch {
          // ignore malformed metadata rows
        }
      });
      return;
    }

    if (sheetName === SETTINGS_SHEET) {
      const settings = Object.fromEntries(
        rawRows
          .map((row) => [String(row.key ?? '').trim(), normalizeCell(row.value)] as const)
          .filter(([key]) => key),
      ) as Partial<AppSettings>;
      if (Object.keys(settings).length > 0) metadata.settings = settings as AppSettings;
      return;
    }

    if (sheetName === CONSTRAINTS_SHEET) {
      const constraints: CustomConstraint[] = rawRows.map((row) => ({
        id: String(normalizeCell(row.id) ?? ''),
        enabled: normalizeCell(row.enabled) === true || normalizeCell(row.enabled) === 'true' || normalizeCell(row.enabled) === 1,
        label: String(normalizeCell(row.label) ?? ''),
        metric: String(normalizeCell(row.metric) ?? 'co2_cap') as CustomConstraint['metric'],
        carrier: String(normalizeCell(row.carrier) ?? ''),
        value: Number(normalizeCell(row.value) ?? 0),
        unit: String(normalizeCell(row.unit) ?? ''),
      }));
      if (constraints.length > 0) metadata.constraints = constraints;
      return;
    }

    if (sheetName === RUN_STATE_SHEET) {
      const rawState = Object.fromEntries(
        rawRows
          .map((row) => [String(row.key ?? '').trim(), normalizeCell(row.value)] as const)
          .filter(([key]) => key),
      ) as Record<string, Primitive>;
      if (Object.keys(rawState).length > 0) {
        metadata.runState = {
          snapshotStart: Number(rawState.snapshotStart ?? 0),
          snapshotEnd: Number(rawState.snapshotEnd ?? 0),
          snapshotWeight: Number(rawState.snapshotWeight ?? 1),
          carbonPrice: Number(rawState.carbonPrice ?? 0),
          forceLp: rawState.forceLp === true || rawState.forceLp === 'true' || rawState.forceLp === 1,
          activeScenarioId: typeof rawState.activeScenarioId === 'string' ? rawState.activeScenarioId : null,
        };
      }
      return;
    }

    if (sheetName === PROVENANCE_SHEET) {
      const rawProvenance = Object.fromEntries(
        rawRows
          .map((row) => [String(row.key ?? '').trim(), normalizeCell(row.value)] as const)
          .filter(([key]) => key),
      ) as Record<string, Primitive>;
      if (Object.keys(rawProvenance).length > 0) {
        metadata.provenance = {
          exportedAt: String(rawProvenance.exportedAt ?? ''),
          exportedFilename: String(rawProvenance.exportedFilename ?? ''),
          schemaCommitSha: String(rawProvenance.schemaCommitSha ?? PYPSA_SCHEMA_META.commit_sha ?? ''),
          schemaGeneratedAt: String(rawProvenance.schemaGeneratedAt ?? PYPSA_SCHEMA_META.generated_at ?? ''),
          importedFromFilename: typeof rawProvenance.importedFromFilename === 'string' ? rawProvenance.importedFromFilename : null,
          importedAt: typeof rawProvenance.importedAt === 'string' ? rawProvenance.importedAt : null,
        };
      }
      return;
    }

    if (sheetName === PLUGIN_ANALYTICS_SHEET) {
      // New format: long rows {moduleId, name, field, part, value}. Old format:
      // one row per module {moduleId, name, ui, data}. Support both.
      const isChunked = rawRows.some((r) => 'field' in r);
      const acc: Record<string, { name: string; ui: string[]; data: string[] }> = {};
      rawRows.forEach((row) => {
        const moduleId = String(row.moduleId ?? '').trim();
        if (!moduleId) return;
        if (!acc[moduleId]) acc[moduleId] = { name: String(row.name ?? moduleId), ui: [], data: [] };
        if (isChunked) {
          const part = Number(row.part ?? 0);
          const value = typeof row.value === 'string' ? row.value : '';
          if (String(row.field) === 'ui') acc[moduleId].ui[part] = value;
          else if (String(row.field) === 'data') acc[moduleId].data[part] = value;
        } else {
          acc[moduleId].ui[0] = typeof row.ui === 'string' ? row.ui : '';
          acc[moduleId].data[0] = typeof row.data === 'string' ? row.data : '';
        }
      });
      const pluginAnalytics: NonNullable<ProjectMetadata['pluginAnalytics']> = {};
      Object.entries(acc).forEach(([moduleId, p]) => {
        const uiStr = p.ui.join('');
        const dataStr = p.data.join('');
        try {
          pluginAnalytics[moduleId] = {
            name: p.name,
            ui: uiStr.trim() ? JSON.parse(uiStr) : {},
            data: dataStr.trim() ? JSON.parse(dataStr) : {},
          };
        } catch {
          pluginAnalytics[moduleId] = { name: p.name, ui: {}, data: {} };
        }
      });
      if (Object.keys(pluginAnalytics).length > 0) metadata.pluginAnalytics = pluginAnalytics;
      return;
    }

    if (sheetName === PLUGIN_CONFIGS_SHEET) {
      // Reverse of the writer above: rows are {moduleId, part, json} chunks.
      // Reassemble each moduleId's chunks in part order, JSON.parse the
      // result, and store under metadata.pluginConfigs.
      const acc: Record<string, string[]> = {};
      rawRows.forEach((row) => {
        const moduleId = String(row.moduleId ?? '').trim();
        if (!moduleId) return;
        const part = Number(row.part ?? 0);
        const json = typeof row.json === 'string' ? row.json : '';
        if (!acc[moduleId]) acc[moduleId] = [];
        acc[moduleId][part] = json;
      });
      const pluginConfigs: Record<string, Record<string, unknown>> = {};
      Object.entries(acc).forEach(([moduleId, chunks]) => {
        try {
          const merged = chunks.join('');
          const parsed = merged.trim() ? JSON.parse(merged) : {};
          if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
            pluginConfigs[moduleId] = parsed as Record<string, unknown>;
          }
        } catch {
          /* skip — corrupt chunk, leave that plugin's config to its defaults */
        }
      });
      if (Object.keys(pluginConfigs).length > 0) metadata.pluginConfigs = pluginConfigs;
      return;
    }

    if (isProjectMetadataSheet(sheetName)) return;

    // Output time-series sheet (e.g. generators-p)? Route to outputs.series.
    const dashIndex = canonical.indexOf('-');
    if (dashIndex > 0) {
      const componentSheet = canonical.slice(0, dashIndex);
      const attr = canonical.slice(dashIndex + 1);
      if (outputSeriesAttrSet(componentSheet).has(attr) || isModuleOutputSeries(componentSheet, attr)) {
        outputs.series[canonical] = rawRows.map((row) =>
          Object.fromEntries(
            Object.entries(row).map(([k, v]) => [k, normalizeCell(v)]),
          ),
        ) as GridRow[];
        return;
      }
    }

    // Static component sheet: split input vs output columns.
    const outStaticAttrs = outputStaticAttrSet(canonical);
    const inputRows: GridRow[] = [];
    const sheetOutputs: Record<string, Record<string, Primitive>> = {};

    rawRows.forEach((rawRow) => {
      const inputPart: GridRow = {};
      const outputPart: Record<string, Primitive> = {};
      let name = '';
      Object.entries(rawRow).forEach(([k, v]) => {
        const cell = normalizeCell(v);
        if (k === 'name') {
          inputPart[k] = cell;
          name = typeof cell === 'string' ? cell : String(cell ?? '');
        } else if (outStaticAttrs.has(k)) {
          if (cell !== null && cell !== '') outputPart[k] = cell;
        } else {
          inputPart[k] = cell;
        }
      });
      inputRows.push(inputPart);
      if (name && Object.keys(outputPart).length > 0) {
        sheetOutputs[name] = outputPart;
      }
    });

    (model as any)[canonical] = inputRows;
    if (Object.keys(sheetOutputs).length > 0) {
      outputs.static[canonical] = sheetOutputs;
    }
  });

  return { model, outputs, metadata };
}

