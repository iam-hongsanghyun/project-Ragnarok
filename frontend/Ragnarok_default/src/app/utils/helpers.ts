import type { LatLngBoundsExpression } from 'leaflet';
import { getDefaultRowForSheet } from 'app/constants';
import { placeAbstractBuses } from 'app/map/abstractPlacement';
import { GridRow, Primitive, SheetName, WorkbookModel } from '../types';
import type { DateFormat } from 'app/project_settings/logic/types';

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

/** A moment as `YYYY-MM-DDTHH:MM:SS` in local time; text that is no moment is shown as it is. */
export function formatInstant(at: string | Date | null | undefined): string {
  if (at === null || at === undefined || at === '') return '';
  const d = at instanceof Date ? at : new Date(at);
  return Number.isNaN(d.getTime()) ? String(at) : `${isoDate(d)}T${isoTime(d)}:${pad2(d.getSeconds())}`;
}

/** A date with a year of two or four digits, and whatever follows it. */
const DATE_RE = /^(\d{1,4})[-/.](\d{1,2})[-/.](\d{1,4})(?:[ T]+(\S.*))?$/;
const TIME_RE = /^(\d{1,2}):(\d{1,2})(?::(\d{1,2})(\.\d+)?)?\s*([AaPp][Mm])?\s*(Z|[+-]\d{2}:?\d{2})?$/;
const ISO_EXAMPLE = '2030-04-03T00:00:00';
const STATE_FORMAT = 'or state the format in Settings, Project defaults, Date format';
const FORMAT_NAMES: Record<DateFormat, string> = { auto: 'auto', dmy: 'day-month-year', mdy: 'month-day-year', ymd: 'year-month-day' };

function daysInMonth(y: number, mo: number): number {
  if (mo === 2) return (y % 4 === 0 && y % 100 !== 0) || y % 400 === 0 ? 29 : 28;
  return [4, 6, 9, 11].includes(mo) ? 30 : 31;
}

/** The parts of a date that does not begin with a four-digit year, else null (`2030-...` can be read one way only). */
function unorderedDate(raw: unknown): RegExpExecArray | null {
  const m = typeof raw === 'string' ? DATE_RE.exec(raw.trim()) : null;
  return m && m[1].length <= 2 && m[3].length !== 3 ? m : null;
}

function civil(m: RegExpExecArray, order: DateFormat): { y: number; mo: number; d: number } | null {
  const [a, b, c] = [Number(m[1]), Number(m[2]), Number(m[3])];
  const [y, mo, d] = order === 'ymd' ? [a, b, c] : order === 'dmy' ? [c, b, a] : [c, a, b];
  const real = mo >= 1 && mo <= 12 && d >= 1 && d <= daysInMonth(y < 100 ? y + 2000 : y, mo);
  return real ? { y, mo, d } : null;
}

/**
 * The day/month order of a COLUMN of date strings. A stated `fmt` wins. In
 * `auto` the values decide only where they leave ONE reading (13/04/2030 has no
 * 13th month). Nothing is guessed: a column that can be read two ways, one that
 * contradicts itself or the stated format, and a year of two digits throw an
 * error that names the column and a value. Same rule as the server
 * (`backend/app/utils/date_text.py`).
 */
export function inferDateOrder(values: readonly unknown[], fmt: DateFormat = 'auto', column = 'snapshot'): DateFormat {
  const proof: Partial<Record<DateFormat, string>> = {};
  let unclear: string | null = null;
  for (const raw of values) {
    const m = unorderedDate(raw);
    if (!m) continue;
    const fits = (['dmy', 'mdy'] as const).filter((o) => civil(m, o));
    if (m[3].length <= 2) {
      if (fits.length > 0 || civil(m, 'ymd')) {
        throw new Error(`${column}: '${m[0]}' has a year of two digits. Write the date as ISO 8601 with a four-digit year, such as ${ISO_EXAMPLE}.`);
      }
      continue;
    }
    if (fits.length === 0 || (fits as DateFormat[]).includes(fmt)) continue;
    if (fmt !== 'auto') {
      throw new Error(`${column}: '${m[0]}' is no date in the stated format ${FORMAT_NAMES[fmt]}. Write ISO 8601 (${ISO_EXAMPLE}) ${STATE_FORMAT}.`);
    }
    if (fits.length === 1) proof[fits[0]] = m[0];
    else if (Number(m[1]) !== Number(m[2])) unclear = m[0];
  }
  if (proof.dmy && proof.mdy) {
    throw new Error(`${column}: '${proof.dmy}' can only be day-month-year and '${proof.mdy}' only month-day-year. Write ISO 8601 (${ISO_EXAMPLE}).`);
  }
  if (unclear && !proof.dmy && !proof.mdy) {
    throw new Error(`${column}: '${unclear}' can be day-month-year or month-day-year. Write ISO 8601 (${ISO_EXAMPLE}) ${STATE_FORMAT}.`);
  }
  if (fmt !== 'auto') return fmt;
  return proof.mdy ? 'mdy' : 'dmy'; // without proof every value reads the same in both
}

/**
 * Convert a date string using an already-decided component order (`ymd`, `dmy`
 * or `mdy`). Calendar-invalid dates (month 13, 31 Feb, hour 25, ...) are
 * returned unchanged. A 4-digit leading component is always the year.
 */
export function normalizeDateWithOrder(raw: string, order: DateFormat): string {
  const m = DATE_RE.exec(raw.trim());
  if (!m) return raw;
  const yearFirst = m[1].length === 4;
  if (!yearFirst && !unorderedDate(raw)) return raw;
  const parts = civil(m, yearFirst ? 'ymd' : order);
  if (!parts || parts.y < 1000) return raw;
  const iso = `${parts.y}-${pad2(parts.mo)}-${pad2(parts.d)}`;
  if (m[4] === undefined) return iso;
  const t = TIME_RE.exec(m[4]);
  if (!t) return raw;
  let hh = Number(t[1]);
  if (t[5]) {
    if (hh < 1 || hh > 12) return raw;
    hh = (hh % 12) + (t[5].toLowerCase() === 'pm' ? 12 : 0);
  }
  const mi = Number(t[2]);
  const ss = Number(t[3] ?? 0);
  if (hh > 23 || mi > 59 || ss > 59) return raw;
  return `${iso}T${pad2(hh)}:${pad2(mi)}:${pad2(ss)}${t[4] ?? ''}${t[6] ?? ''}`;
}

/**
 * Convert one date string written in the user's declared INPUT format (`fmt`)
 * into ISO (YYYY-MM-DD, plus THH:MM:SS when a time part is present). Strings
 * that are no calendar date are returned unchanged; one that can be read two
 * ways throws. For a whole column use `inferDateOrder` + `normalizeDateWithOrder`.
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
