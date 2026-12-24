/** Outages and maintenance by part of the system (backend/app/server/routes_outages.py). They read the SESSION workbook: push the working model first. */
import { API_BASE } from 'app/constants';
import { DEFAULT_SESSION_ID } from 'app/session/api/session';
import type { SheetRow } from 'structure/stages/chain/api';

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

async function call<T>(path: string, body?: Record<string, unknown>): Promise<T> {
  const resp = await fetch(`${API_BASE}${path}`, body && {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ sessionId: DEFAULT_SESSION_ID, ...body }),
  });
  if (!resp.ok) {
    let detail = resp.statusText;
    try { detail = (await resp.json())?.detail ?? detail; } catch { /* non-JSON */ }
    throw new Error(detail);
  }
  return resp.json() as Promise<T>;
}

const one = async (answer: Promise<{ parts: OutagePart[] }>) => (await answer).parts[0];

export const getOutages = (part: PartKey) => one(call(`/api/outages?${new URLSearchParams({ session_id: DEFAULT_SESSION_ID, part })}`));

/** Each row names the asset and the columns that change; `null` clears one. */
export const setOutages = (part: PartKey, rows: Record<string, Cell>[]) => one(call('/api/outages', { part, rows }));

/** Replace the dates of the assets of one part; the dates of the others stay. */
export const setPartSchedule = (part: PartKey, schedule: SheetRow[]) => call<unknown>('/api/chain/maintenance', { part, schedule });
