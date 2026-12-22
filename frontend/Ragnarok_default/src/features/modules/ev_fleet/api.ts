/**
 * EV fleet module (backend/app/modules/ev_fleet/routes.py): EVs at a fixed bus as storage units (smart charging, vehicle-to-grid).
 *
 *  - `GET  /api/ev-fleet/defaults`: default parameters and hour-of-day profiles, the buses, the fleets the workbook holds.
 *  - `POST /api/ev-fleet/preview` and `/apply`: the `ev_*` storage units and series columns the module writes.
 *
 * All read the SESSION workbook; the caller pushes the browser's working model first and reloads it after an apply.
 */
import { API_BASE } from 'lib/constants';
import { DEFAULT_SESSION_ID } from 'features/core/session/api/session';
import type { EvFleetConfig } from 'lib/types';

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(`${API_BASE}${path}`, init);
  if (!resp.ok) {
    let detail = resp.statusText;
    try { detail = (await resp.json())?.detail ?? detail; } catch { /* non-JSON */ }
    throw new Error(detail);
  }
  return resp.json() as Promise<T>;
}

const post = <T>(path: string, body: Record<string, unknown>) => request<T>(path, {
  method: 'POST', headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify({ sessionId: DEFAULT_SESSION_ID, ...body }),
});

export interface EvFleetDefaults {
  defaults: {
    parameters: Record<string, { value: number | boolean | null; unit: string; verified: string; note?: string }>;
    profiles: Record<'availability' | 'driving', { about: string; verified: string; values: number[] }>;
  };
  buses: string[];
  fleets: string[];
}

export interface EvFleetSummary {
  name: string;
  bus: string;
  batteryMWh: number;
  chargeMW: number;
  v2gMW: number;
  dailyDrivingMWh: number;
}

export interface EvFleetPreview {
  /** Names of the ev_* rows and series columns a previous apply already wrote, by sheet. */
  existing: Record<string, string[]>;
  /** Static rows the module would write, by sheet. */
  rows: Record<string, Record<string, unknown>[]>;
  /** Series columns the module would write, by sheet. */
  series: Record<string, string[]>;
  removed: Record<string, string[]>;
  /** Sheets an apply would change (empty when the workbook already holds exactly these rows). */
  sheets: string[];
  fleets: EvFleetSummary[];
  notes: string[];
}

export interface EvFleetApplied extends Omit<EvFleetPreview, 'existing' | 'sheets'> {
  sheetsWritten: string[];
}

export const getEvFleetDefaults = () =>
  request<EvFleetDefaults>(`/api/ev-fleet/defaults?session_id=${encodeURIComponent(DEFAULT_SESSION_ID)}`);

export const previewEvFleets = (config: EvFleetConfig) => post<EvFleetPreview>('/api/ev-fleet/preview', { config });

export const applyEvFleets = (config: EvFleetConfig) => post<EvFleetApplied>('/api/ev-fleet/apply', { config });
