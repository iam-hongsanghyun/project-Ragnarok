import type { LatLngBoundsExpression } from 'leaflet';
import { getDefaultRowForSheet } from 'lib/constants';
import { placeAbstractBuses } from 'lib/map/abstractPlacement';
import { GridRow, Primitive, SheetName, WorkbookModel } from '../types';
import type { DateFormat } from 'features/core/settings/logic/types';

export const DEFAULT_CARRIER_PALETTE = [
  '#4e79a7', '#f28e2b', '#e15759', '#76b7b2', '#59a14f',
  '#edc948', '#b07aa1', '#ff9da7', '#9c755f', '#bab0ab',
  '#1f77b4', '#ff7f0e', '#2ca02c', '#d62728', '#9467bd',
  '#8c564b', '#e377c2', '#7f7f7f', '#bcbd22', '#17becf',
  '#393b79', '#637939', '#8c6d31', '#843c39', '#7b4173',
  '#3182bd', '#31a354', '#756bb1', '#636363', '#e6550d',
];

let carrierColorOverrides: Record<string, string> = {};

export function numberValue(value: Primitive | string | number | undefined): number {
  if (typeof value === 'number') return Number.isFinite(value) ? value : 0;
  if (typeof value === 'string') {
    const parsed = Number(value);
    return Number.isFinite(parsed) ? parsed : 0;
  }
  if (typeof value === 'boolean') return value ? 1 : 0;
  return 0;
}

export function stringValue(value: Primitive | undefined): string {
  if (value === null || value === undefined) return '';
  return String(value);
}

export function hashColor(value: string): string {
  let hash = 0;
  for (let index = 0; index < value.length; index += 1) {
    hash = value.charCodeAt(index) + ((hash << 5) - hash);
  }
  const hue = Math.abs(hash) % 360;
  return `hsl(${hue} 65% 46%)`;
}

function hashIndex(value: string, size: number): number {
  let hash = 0;
  for (let index = 0; index < value.length; index += 1) {
    hash = value.charCodeAt(index) + ((hash << 5) - hash);
  }
  return Math.abs(hash) % size;
}

function normalizeCarrierKey(value: string): string {
  return value.trim().toLowerCase();
}

function paletteColor(value: string): string {
  return DEFAULT_CARRIER_PALETTE[hashIndex(normalizeCarrierKey(value), DEFAULT_CARRIER_PALETTE.length)];
}

export function setCarrierColorOverrides(rows: GridRow[] | undefined | null): void {
  const next: Record<string, string> = {};
  (rows ?? []).forEach((row) => {
    const name = String(row.name ?? '').trim();
    const color = String(row.color ?? '').trim();
    if (!name || !color) return;
    next[normalizeCarrierKey(name)] = color;
  });
  carrierColorOverrides = next;
}

function normalizeHexColor(value: string): string {
  const raw = value.trim();
  if (!raw) return '';
  if (/^#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$/.test(raw)) return raw;
  return '';
}

export function clamp(value: number, min: number, max: number) {
  return Math.min(max, Math.max(min, value));
}

export function inferInputValue(raw: string, current: Primitive): Primitive {
  if (raw === '') return '';
  if (typeof current === 'number') {
    const parsed = Number(raw);
    return Number.isFinite(parsed) ? parsed : current;
  }
  if (typeof current === 'boolean') return raw.toLowerCase() === 'true';
  if (raw.toLowerCase() === 'true') return true;
  if (raw.toLowerCase() === 'false') return false;
  const parsed = Number(raw);
  if (Number.isFinite(parsed) && /^-?\d+(\.\d+)?$/.test(raw.trim())) return parsed;
  return raw;
}

export function getColumns(rows: GridRow[], sheet: SheetName): string[] {
  const ordered = new Set<string>(Object.keys(getDefaultRowForSheet(sheet)));
  rows.forEach((row) => Object.keys(row).forEach((key) => ordered.add(key)));
  const cols = Array.from(ordered);
  // Pin 'name' as the first data column on every static sheet
  const nameIdx = cols.indexOf('name');
  if (nameIdx > 0) {
    cols.splice(nameIdx, 1);
    cols.unshift('name');
  }
  return cols;
}

/** For temporal (_t) sheets the first column is the snapshot/timestamp key. */
export function getTsFirstCol(rows: GridRow[]): string {
  if (!rows.length) return 'snapshot';
  const keys = Object.keys(rows[0]);
  // Prefer explicit timestamp-like names; fall back to the very first key
  return (
    keys.find((k) => ['snapshot', 'datetime', 'timestamp', 'time'].includes(k.toLowerCase())) ??
    keys[0] ??
    'snapshot'
  );
}

export function carrierColor(carrier: string): string {
  const raw = String(carrier || '').trim();
  if (!raw) return '#94a3b8';
  return carrierColorOverrides[normalizeCarrierKey(raw)] ?? paletteColor(raw);
}

export function resolvedColor(explicitColor: Primitive | undefined, carrier?: Primitive | undefined): string {
  const direct = normalizeHexColor(String(explicitColor ?? ''));
  if (direct) return direct;
  return carrierColor(String(carrier ?? ''));
}

// Carrier names to treat as non-renewable even though they carry a zero
// emission factor (`co2_emissions <= 0`). Nuclear is zero-carbon but not
// renewable, and has no schema signal distinguishing it from wind/solar/hydro
// besides its name — the one explicit exclusion this needs. Storage carriers
// (batteries, pumped hydro, …) are excluded separately in `isRenewableCarrier`,
// derived from the model itself rather than hardcoded.
const NON_RENEWABLE_ZERO_EF_CARRIERS = new Set(['nuclear']);

/** Carrier names used by any storage component (storage_units / stores) in the
 *  model. A storage carrier merely re-dispatches energy generated elsewhere,
 *  so even a zero-emission one (e.g. a battery) isn't "renewable" generation. */
export function storageCarrierSet(model: WorkbookModel): Set<string> {
  const out = new Set<string>();
  for (const row of model.storage_units ?? []) {
    const c = stringValue(row.carrier);
    if (c) out.add(c);
  }
  for (const row of model.stores ?? []) {
    const c = stringValue(row.carrier);
    if (c) out.add(c);
  }
  return out;
}

/** Whether a carrier counts as "renewable" for a KPI/share tally: zero (or
 *  negative) emission factor, excluding storage carriers (they move energy,
 *  not generate it — see `storageCarrierSet`) and the small explicit
 *  non-renewable-but-zero-EF set above (nuclear). */
export function isRenewableCarrier(
  carrier: string, co2Emissions: number, storageCarriers: Set<string>,
): boolean {
  if (co2Emissions > 0) return false;
  if (storageCarriers.has(carrier)) return false;
  return !NON_RENEWABLE_ZERO_EF_CARRIERS.has(carrier.trim().toLowerCase());
}

export function orderByCarrierRows(carrierRows: GridRow[], keys: string[]): string[] {
  const ordered = carrierRows
    .map((row) => stringValue(row.name).trim())
    .filter((name) => name && keys.includes(name));
  const remainder = keys.filter((key) => !ordered.includes(key));
  return [...ordered, ...remainder];
}

/**
 * Map a line loading percentage (0–100+) to a colour on a
 * green → yellow → red traffic-light scale.
 */
/** Diverging teal → light-grey → red scale for nodal price maps. */
export function priceColor(value: number, min: number, max: number): string {
  if (min >= max) return '#0f766e';
  const t = Math.max(0, Math.min(1, (value - min) / (max - min)));
  const lerp = (a: number, b: number, s: number) => Math.round(a + (b - a) * s);
  const [r1, g1, b1] = [15, 118, 110]; // #0f766e (low price)
  const [rm, gm, bm] = [241, 245, 249]; // #f1f5f9  (mid / average)
  const [r2, g2, b2] = [220, 38,  38];  // #dc2626  (high price)
  if (t <= 0.5) {
    const s = t * 2;
    return `rgb(${lerp(r1, rm, s)},${lerp(g1, gm, s)},${lerp(b1, bm, s)})`;
  }
  const s = (t - 0.5) * 2;
  return `rgb(${lerp(rm, r2, s)},${lerp(gm, g2, s)},${lerp(bm, b2, s)})`;
}

export function loadingColor(pct: number): string {
  const t = Math.max(0, Math.min(1, pct / 100));
  if (t <= 0.5) {
    // green (#22c55e) → yellow (#f59e0b)
    const u = t * 2;
    const r = Math.round(34 + (245 - 34) * u);
    const g = Math.round(197 + (158 - 197) * u);
    const b = Math.round(94 + (11 - 94) * u);
    return `rgb(${r},${g},${b})`;
  } else {
    // yellow (#f59e0b) → red (#dc2626)
    const u = (t - 0.5) * 2;
    const r = Math.round(245 + (220 - 245) * u);
    const g = Math.round(158 + (38 - 158) * u);
    const b = Math.round(11 + (38 - 11) * u);
    return `rgb(${r},${g},${b})`;
  }
}

/** Return [lat, lng] from a row if x and y are both non-empty, else null. */
export function rowCoords(row: GridRow): [number, number] | null {
  const x = row.x; const y = row.y;
  if (x === undefined || x === null || x === '' || y === undefined || y === null || y === '') return null;
  return [numberValue(y), numberValue(x)];
}

export function getBounds(model: WorkbookModel): LatLngBoundsExpression | null {
  // WorkbookModel is a Record<string, GridRow[]>, but a workbook freshly
  // loaded from localStorage (or built before the schema bootstrap
  // populated SHEETS) can be missing required keys. Coalesce with [] so
  // the readers never throw — getBounds returning null on an empty
  // model is the right shape for the map layer anyway.
  const buses = model.buses ?? [];
  const generators = model.generators ?? [];
  const busPoints = buses.flatMap((bus) => { const c = rowCoords(bus); return c ? [c] : []; });
  const genPoints = generators.flatMap((g) => { const c = rowCoords(g); return c ? [c] : []; });
  const points = [...busPoints, ...genPoints];
  return points.length ? points : null;
}

export function getBusIndex(model: WorkbookModel): Record<string, GridRow> {
  const index: Record<string, GridRow> = {};
  (model.buses ?? []).forEach((bus) => {
    index[stringValue(bus.name)] = bus;
  });
  // M1 — non-geographic (H₂/CO₂/heat) buses carry no x/y and used to vanish
  // from the maps, taking their conversion Links with them. Give them a
  // deterministic synthetic position (offset from a linked anchor, else an
  // edge column) and mark them `__abstract` so maps can style them distinctly.
  // Placement lives on a COPY — the model rows stay untouched.
  const { placed } = placeAbstractBuses(model.buses ?? [], model.links ?? []);
  for (const [name, pos] of Object.entries(placed)) {
    const original = index[name];
    if (original) index[name] = { ...original, x: pos.x, y: pos.y, __abstract: true };
  }
  return index;
}

const pad2 = (n: number): string => String(n).padStart(2, '0');

/** Canonical ISO date portion (YYYY-MM-DD) from local components — never UTC, so the calendar day never shifts. */
export function isoDate(d: Date): string {
  return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}`;
}

/** Canonical 24h time portion (HH:MM) from local components. */
export function isoTime(d: Date): string {
  return `${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
}

/** ISO `YYYY-MM-DDTHH:MM` (the `T` separator, never a space or locale form). */
export function formatTimestamp(raw?: string) {
  if (!raw) return '';
  const date = new Date(raw);
  if (Number.isNaN(date.getTime())) return raw;
  return `${isoDate(date)}T${isoTime(date)}`;
}

const DATE_RE = /^(\d{1,4})[-/.](\d{1,2})[-/.](\d{1,4})(?:[ T](\d{1,2}):(\d{1,2})(?::(\d{1,2}))?)?$/;

function daysInMonth(y: number, mo: number): number {
  if (mo === 2) return (y % 4 === 0 && y % 100 !== 0) || y % 400 === 0 ? 29 : 28;
  return [4, 6, 9, 11].includes(mo) ? 30 : 31;
}

/**
 * Decide the day/month order of a COLUMN of date strings once. An explicit
 * `fmt` wins. In `auto` the whole column votes: a first component > 12 can only
 * be a day (dmy), a second component > 12 can only be a day (mdy). A column with
 * no such evidence stays on the historical `mdy` default; contradictory evidence
 * also falls back to `mdy`, and the per-cell validity check then leaves the
 * impossible cells unchanged rather than silently swapping them. Strings whose
 * first component is a 4-digit year are always ymd and do not vote.
 */
export function inferDateOrder(values: readonly string[], fmt: DateFormat = 'auto'): DateFormat {
  if (fmt !== 'auto') return fmt;
  let firstIsDay = false;
  let secondIsDay = false;
  for (const raw of values) {
    if (typeof raw !== 'string') continue;
    const m = DATE_RE.exec(raw.trim());
    if (!m || m[1].length === 4) continue;
    if (parseInt(m[1], 10) > 12) firstIsDay = true;
    if (parseInt(m[2], 10) > 12) secondIsDay = true;
  }
  if (firstIsDay && !secondIsDay) return 'dmy';
  return 'mdy';
}

/**
 * Convert a date string using an already-decided component order (`ymd`, `dmy`
 * or `mdy`). Calendar-invalid dates (month 13, 31 Feb, hour 25, ...) are
 * returned unchanged so a wrong guess never fabricates a different valid date.
 */
export function normalizeDateWithOrder(raw: string, fmt: DateFormat): string {
  const m = DATE_RE.exec(raw.trim());
  if (!m) return raw;
  const parts = [parseInt(m[1], 10), parseInt(m[2], 10), parseInt(m[3], 10)];
  // A 4-digit leading component is unambiguously the year (no real date has a
  // 4-digit day or month), so it always wins over the user's input-format
  // setting (plugin output is always ISO/YMD).
  const order: DateFormat = m[1].length === 4 ? 'ymd' : fmt === 'auto' ? 'mdy' : fmt;
  let y: number, mo: number, d: number;
  if (order === 'ymd') [y, mo, d] = parts;
  else if (order === 'dmy') [d, mo, y] = parts;
  else [mo, d, y] = parts; // mdy
  if (y < 100) y += 2000;
  if (mo < 1 || mo > 12 || d < 1 || d > daysInMonth(y, mo)) return raw;
  let iso = `${y}-${pad2(mo)}-${pad2(d)}`;
  if (m[4] !== undefined) {
    const hh = parseInt(m[4], 10);
    const mi = parseInt(m[5], 10);
    const ss = m[6] ? parseInt(m[6], 10) : 0;
    if (hh > 23 || mi > 59 || ss > 59) return raw;
    iso += `T${pad2(hh)}:${pad2(mi)}:${pad2(ss)}`;
  }
  return iso;
}

/**
 * Convert one date string written in the user's declared INPUT format (`fmt`)
 * into the canonical ISO target (YYYY-MM-DD, plus THH:MM:SS when a time part
 * is present). Strings that don't match a numeric date (or are not a real
 * calendar date) are returned unchanged. For a whole column prefer
 * `inferDateOrder` + `normalizeDateWithOrder` so every cell uses one order.
 */
export function normalizeDateToIso(raw: string, fmt: DateFormat = 'auto'): string {
  return normalizeDateWithOrder(raw, inferDateOrder([raw], fmt));
}

export function snapshotMaxFromWorkbook(rows: GridRow[]): number {
  if (!rows || rows.length === 0) return 1;
  for (const row of rows) {
    const label = String(row.snapshot ?? row.name ?? row.datetime ?? '').trim().toLowerCase();
    if (label === 'now' || label === '') return 1;
  }
  return rows.length;
}
