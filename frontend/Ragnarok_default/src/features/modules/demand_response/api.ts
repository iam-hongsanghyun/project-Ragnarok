/**
 * Demand-response step (backend/app/modules/demand_response/routes.py): a visible workbook step with a preview.
 *
 *  - `POST /api/demand-response/preview` and `/apply`: the `dr_*` rows the demand-response module writes.
 *  - `/api/flex-demand` (backend/app/modules/demand_response/routes_flex.py): the flexible demand resources of the project.
 *
 * It reads the SESSION workbook; the caller pushes the browser's working model first and reloads it after an apply.
 */
import { API_BASE } from 'lib/constants';
import { DEFAULT_SESSION_ID } from 'features/core/session/api/session';
import type { DemandResponseConfig } from 'lib/types';

const post = <T,>(path: string, body: Record<string, unknown>): Promise<T> => request<T>(path, {
  method: 'POST', headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify({ sessionId: DEFAULT_SESSION_ID, ...body }),
});

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(`${API_BASE}${path}`, init);
  if (!resp.ok) {
    let detail = resp.statusText;
    try { detail = (await resp.json())?.detail ?? detail; } catch { /* non-JSON */ }
    throw new Error(detail);
  }
  return resp.json() as Promise<T>;
}

type SheetRows = Record<string, Record<string, unknown>[]>;

/** Row names by sheet. */
type SheetNames = Record<string, string[]>;

export interface DemandResponsePreview {
  /** Names of the dr_* rows a previous apply already wrote, by sheet. */
  existing: SheetNames;
  /** Rows the module would write for the config, by sheet. */
  rows: SheetRows;
  /** Names of the rows an apply would remove (a disabled config removes the module's rows), by sheet. */
  removed: SheetNames;
  /** Sheets an apply would change (empty when the workbook already holds exactly these rows). */
  sheets: string[];
  notes: string[];
}

export interface DemandResponseApplied {
  rows: SheetRows;
  removed: SheetNames;
  sheetsWritten: string[];
  notes: string[];
}

export const previewDemandResponse = (config: DemandResponseConfig) =>
  post<DemandResponsePreview>('/api/demand-response/preview', { config });

export const applyDemandResponse = (config: DemandResponseConfig) =>
  post<DemandResponseApplied>('/api/demand-response/apply', { config });

// ── flexible demand resources ───────────────────────────────────────────────

export type FlexKind = 'shift' | 'reduce' | 'serve' | 'site';

/** One row of `RAGNAROK_FlexDemand` (docs/flexible-demand.md): MW, MWh, MW/h, currency per MWh. Blank = not stated. */
export interface FlexResourceRow {
  name: string;
  kind: FlexKind;
  /** The load; for a site the load or the `serve` resource it draws for. */
  load?: string | null;
  bus?: string | null;
  p_min_mw?: number | null;
  p_max_mw?: number | null;
  energy_mwh?: number | null;
  /** Period of `energy_mwh`: day, week, month, year or hours such as 36h. Blank = the whole run. */
  per?: string | null;
  start?: string | null;
  end?: string | null;
  ramp_mw_per_h?: number | null;
  cost?: number | null;
  /** Only for a site: MWh drawn per MWh served. Blank = 1. */
  factor?: number | null;
  /** Only for `reduce`: limits on its calls (hours), and the levels it can use, in MW or as a share of the load (`10%, 20%`). */
  max_calls?: number | null;
  min_call_h?: number | null;
  max_call_h?: number | null;
  rest_h?: number | null;
  levels?: string | null;
}

export interface FlexDemandList {
  sheet: string;
  /** `hourlyMin` / `hourlyMax`: the resource has values in the hourly sheets. */
  resources: (FlexResourceRow & { hourlyMin: boolean; hourlyMax: boolean })[];
  /** Why a run would stop, or null. */
  problem: string | null;
  loads: string[];
  buses: string[];
}

export interface FlexDemandPreview {
  /** The components a run would add, by sheet. */
  components: SheetRows;
  notes: string[];
}

export const listFlexDemand = () =>
  request<FlexDemandList>(`/api/flex-demand?session_id=${encodeURIComponent(DEFAULT_SESSION_ID)}`);

/** `pMinSeries` / `pMaxSeries`: MW by hour, one per snapshot in order; `[]` removes them, `null` keeps what is stored. */
export const setFlexDemand = (resource: FlexResourceRow, pMinSeries: number[] | null, pMaxSeries: number[] | null) =>
  post<Omit<FlexDemandList, 'loads' | 'buses'>>('/api/flex-demand/set', { resource, pMinSeries, pMaxSeries });

export const removeFlexDemand = (name: string) =>
  post<Omit<FlexDemandList, 'loads' | 'buses'>>('/api/flex-demand/remove', { name });

export const previewFlexDemand = () => post<FlexDemandPreview>('/api/flex-demand/preview', {});
