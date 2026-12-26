/**
 * Outages and maintenance: by part of the system (backend/app/outages), and the maintenance dates and partial outages of the whole one
 * (`/api/chain/maintenance`, `/api/chain/partial-outages`). They read the SESSION workbook: push the working model first.
 */
import { API_BASE } from 'app/constants';
import { DEFAULT_SESSION_ID } from 'app/session/api/session';

export type SheetRow = Record<string, string | number | null | undefined>;

export type PartKey = 'network' | 'generation' | 'renewables' | 'storage';
export type Cell = string | number | boolean | null;

export interface OutageAsset {
  /** The sheet. */
  component: string;
  name: string;
  carrier: string | null;
  /** Fails at random: with the default rate when it states none, only when it states a rate, or never. */
  fails: 'default' | 'stated' | 'never';
  /** What can be set for it here. */
  columns: string[];
  values: Record<string, Cell>;
  schedule: SheetRow[];
}

export interface OutagePart {
  part: PartKey;
  /** What can and cannot be set for these assets. */
  note: string;
  assets: OutageAsset[];
  /** The chain settings that act on them, each one value for the whole system. */
  settings: { key: string; label: string; value: string | number; unit?: string | null }[];
}

/** One unit of a placement. `class`: own rows, outage in `p_max_pu`, placed, or nothing to place. */
export interface MaintenanceUnit {
  component: string;
  name: string;
  class: 'schedule' | 'series' | 'place' | 'none';
  reason: string;
  /** MW out during an outage. */
  mw: number;
  outages: SheetRow[];
}

/** Whether PASA kept the operating reserve free, and at most how much of it (MW). */
export interface PasaReserve {
  counted: boolean;
  peakMw: number;
  note: string;
}

export interface PlacedMaintenance {
  /** Missing in plans made before PASA could count the reserve. */
  reserve?: PasaReserve;
  units: MaintenanceUnit[];
  placed: number;
  method: string;
  notes: string[];
  /** Highest daily peak of net load plus what is out (MW), without and with the placed outages. */
  peakBefore: number;
  peakAfter: number;
}

export interface MaintenancePlan extends PlacedMaintenance {
  /** The whole new schedule sheet. */
  rows: SheetRow[];
  applied: boolean;
}

export interface MaintenanceInfo {
  schedule: SheetRow[];
  rules: SheetRow[];
  /** Units that need maintenance and have no dates. */
  waiting: string[];
  ruleKinds: string[];
  components: string[];
}

/** The stated settings of the placement; a missing key means the starting value. */
export type PlacementSettings = Record<string, string | number>;

async function call<T>(path: string, body?: Record<string, unknown>): Promise<T> {
  const resp = await fetch(`${API_BASE}${path}`, body && {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ sessionId: DEFAULT_SESSION_ID, ...body }),
  });
  if (!resp.ok) {
    let detail: unknown = resp.statusText;
    try { detail = (await resp.json())?.detail ?? detail; } catch { /* non-JSON */ }
    throw new Error(typeof detail === 'string' ? detail : JSON.stringify(detail));
  }
  return resp.json() as Promise<T>;
}

const one = async (answer: Promise<{ parts: OutagePart[] }>) => (await answer).parts[0];

export const getOutages = (part: PartKey) => one(call(`/api/outages?${new URLSearchParams({ session_id: DEFAULT_SESSION_ID, part })}`));

/** Each row names the asset and the columns that change; `null` clears one. */
export const setOutages = (part: PartKey, rows: Record<string, Cell>[]) => one(call('/api/outages', { part, rows }));

/** Replace the dates of the assets of one part; the dates of the others stay. */
export const setPartSchedule = (part: PartKey, schedule: SheetRow[]) => call<unknown>('/api/chain/maintenance', { part, schedule });

// ── the whole system ──

export const getMaintenance = () => call<MaintenanceInfo>(`/api/chain/maintenance?${new URLSearchParams({ session_id: DEFAULT_SESSION_ID })}`);

/** Where the outages would go; nothing is written. */
export const planMaintenance = (settings: PlacementSettings) => call<MaintenancePlan>('/api/chain/maintenance/place', { settings, apply: false });

/** Place them and write the dates into the project. */
export const placeMaintenance = (settings: PlacementSettings) => call<MaintenancePlan>('/api/chain/maintenance/place', { settings });

/** The units that can be partly out; `problem` is what a run would refuse. */
export interface PartialOutagesInfo {
  rows: SheetRow[];
  problem: string | null;
}

export const getPartialOutages = () => call<PartialOutagesInfo>(`/api/chain/partial-outages?${new URLSearchParams({ session_id: DEFAULT_SESSION_ID })}`);

/** Make `rows` all partial outages of the project. */
export const setPartialOutages = (rows: SheetRow[]) => call<PartialOutagesInfo>('/api/chain/partial-outages', { rows });

/** Replace the schedule, the limits, or both. */
export const setMaintenance = (sheets: { schedule?: SheetRow[]; rules?: SheetRow[] }) => call<MaintenanceInfo>('/api/chain/maintenance', sheets);
