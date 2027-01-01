import { GridRow, Primitive, RollingHorizonConfig, WorkbookModel } from 'app/types';
import { ROLLING_CONFIG_SHEET } from 'app/workbook/sheetNames';

function primitiveBoolean(value: Primitive, fallback: boolean): boolean {
  if (typeof value === 'boolean') return value;
  if (typeof value === 'number') return value !== 0;
  if (typeof value === 'string') {
    const normalized = value.trim().toLowerCase();
    if (normalized === 'true' || normalized === '1' || normalized === 'yes') return true;
    if (normalized === 'false' || normalized === '0' || normalized === 'no') return false;
  }
  return fallback;
}

function primitiveNumber(value: Primitive, fallback: number | null = null): number | null {
  if (typeof value === 'number' && Number.isFinite(value)) return value;
  if (typeof value === 'string' && value.trim() !== '') {
    const parsed = Number(value);
    if (Number.isFinite(parsed)) return parsed;
  }
  return fallback;
}

/** A whole number of at least `least`; null where none is stated. */
function statedCount(value: number | null | undefined, least: number): number | null {
  return value === null || value === undefined || !Number.isFinite(value) ? null : Math.max(least, Math.floor(value));
}

export function defaultRollingConfig(): RollingHorizonConfig {
  return {
    enabled: false,
    horizonSnapshots: null,
    overlapSnapshots: null,
    stepSnapshots: null,
  };
}

export function deriveRollingStepSnapshots(
  horizonSnapshots: number,
  overlapSnapshots: number,
): number {
  return Math.max(1, horizonSnapshots - overlapSnapshots);
}

export function normalizeRollingConfig(config: RollingHorizonConfig): RollingHorizonConfig {
  const horizonSnapshots = statedCount(config.horizonSnapshots, 1);
  const stated = statedCount(config.overlapSnapshots, 0);
  const overlapSnapshots = stated === null || horizonSnapshots === null ? stated : Math.min(stated, horizonSnapshots - 1);
  return {
    ...config,
    horizonSnapshots,
    overlapSnapshots,
    stepSnapshots: horizonSnapshots === null || overlapSnapshots === null ? null : deriveRollingStepSnapshots(horizonSnapshots, overlapSnapshots),
  };
}

/** Window and overlap in hours at a snapshot step of `stepHours`: what the UI shows and the backend converts back. One that is not stated is left out. */
export function rollingHours(horizonSnapshots: number | null, overlapSnapshots: number | null, stepHours: number): { horizonHours?: number; overlapHours?: number } {
  const w = stepHours > 0 ? stepHours : 1;
  return {
    ...(horizonSnapshots === null ? {} : { horizonHours: horizonSnapshots * w }),
    ...(overlapSnapshots === null ? {} : { overlapHours: overlapSnapshots * w }),
  };
}

/** Snapshots a number of hours covers at `stepHours` — ceil(hours / step), the backend's own conversion. */
export function hoursToSnapshots(hours: number, stepHours: number): number {
  const w = stepHours > 0 ? stepHours : 1;
  return Math.max(0, Math.ceil(hours / w - 1e-9));
}

export function readRollingConfigFromModel(model: WorkbookModel): RollingHorizonConfig {
  const configRow = (model[ROLLING_CONFIG_SHEET] ?? [])[0] ?? {};
  const horizonHours = primitiveNumber(configRow.horizonHours as Primitive, null);
  const overlapHours = primitiveNumber(configRow.overlapHours as Primitive, null);
  // A blank cell is "automatic", not 0 (Number('') is 0).
  const penalty = configRow.terminalSocPenalty === '' ? null : primitiveNumber(configRow.terminalSocPenalty as Primitive, null);
  const lookahead = configRow.lookaheadDays === '' ? null : primitiveNumber(configRow.lookaheadDays as Primitive, null);
  const startDay = configRow.monthStartDay === '' ? null : primitiveNumber(configRow.monthStartDay as Primitive, null);
  const anchor = String(configRow.windowAnchor ?? '').trim();
  const next = normalizeRollingConfig({
    enabled: primitiveBoolean(configRow.enabled as Primitive, false),
    horizonSnapshots: primitiveNumber(configRow.horizonSnapshots as Primitive),
    overlapSnapshots: primitiveNumber(configRow.overlapSnapshots as Primitive),
    stepSnapshots: null,
    ...(horizonHours !== null ? { horizonHours } : {}),
    ...(overlapHours !== null ? { overlapHours } : {}),
    terminalSoc: primitiveBoolean(configRow.terminalSoc as Primitive, false),
    ...(penalty !== null && penalty >= 0 ? { terminalSocPenalty: penalty } : {}),
    ...(String(configRow.window ?? '').toLowerCase() === 'month' ? { window: 'month' as const } : {}),
    ...(lookahead !== null && lookahead >= 0 ? { lookaheadDays: lookahead } : {}),
    ...(startDay !== null ? { monthStartDay: startDay } : {}),
    ...(anchor ? { windowAnchor: anchor } : {}),
  });
  return next;
}

export function writeRollingConfigToModel(
  model: WorkbookModel,
  config: RollingHorizonConfig,
): WorkbookModel {
  const normalized = normalizeRollingConfig(config);
  const configRows: GridRow[] = [{
    enabled: normalized.enabled,
    horizonSnapshots: normalized.horizonSnapshots,
    overlapSnapshots: normalized.overlapSnapshots,
    stepSnapshots: normalized.stepSnapshots,
    ...(normalized.horizonHours !== undefined ? { horizonHours: normalized.horizonHours } : {}),
    ...(normalized.overlapHours !== undefined ? { overlapHours: normalized.overlapHours } : {}),
    terminalSoc: Boolean(normalized.terminalSoc),
    ...(normalized.terminalSocPenalty !== undefined ? { terminalSocPenalty: normalized.terminalSocPenalty } : {}),
    ...(normalized.window === 'month' ? { window: 'month' } : {}),
    ...(normalized.lookaheadDays !== undefined ? { lookaheadDays: normalized.lookaheadDays } : {}),
    ...(normalized.monthStartDay !== undefined ? { monthStartDay: normalized.monthStartDay } : {}),
    ...(normalized.windowAnchor ? { windowAnchor: normalized.windowAnchor } : {}),
  }];
  return {
    ...model,
    [ROLLING_CONFIG_SHEET]: configRows,
  };
}

/** Fixed-length windows over `total` rows. `first` > 0: the first window settles that many rows (the run starts between two window starts). */
export function computeWindows(total: number, horizon: number, overlap: number, first = 0): Array<{ start: number; end: number }> {
  const step = Math.max(1, horizon - overlap);
  const windows = first > 0 && total > 0 ? [{ start: 0, end: Math.min(total, first + overlap) }] : [];
  for (let start = Math.max(0, first); start < total; start += step) windows.push({ start, end: Math.min(total, start + horizon) });
  return windows;
}

/** Rows the first window settles so that a later one starts at the anchor or whole steps from it; 0 without dates (the backend's rule, run/engine/rolling.py). */
export function firstWindowRows(anchor: string | undefined, firstSnapshot: unknown, step: number, stepHours: number): number {
  // Both are wall-clock times without a zone, so both are read as UTC.
  const at = (text: string) => Date.parse(`${text.trim().replace(' ', 'T').replace(/^(\d{4}-\d{2}-\d{2})$/, '$1T00:00').replace(/Z$/, '')}Z`);
  if (!anchor) return 0;
  const gap = (at(anchor) - at(String(firstSnapshot ?? ''))) / 3.6e6;
  if (!Number.isFinite(gap)) return 0;
  const cycle = step * stepHours;
  return Math.ceil((((gap % cycle) + cycle) % cycle) / stepHours - 1e-9) % step;
}

export function sameRollingConfig(left: RollingHorizonConfig, right: RollingHorizonConfig): boolean {
  return JSON.stringify(normalizeRollingConfig(left)) === JSON.stringify(normalizeRollingConfig(right));
}
