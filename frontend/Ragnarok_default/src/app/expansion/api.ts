/** What each part can still expand: `POST /api/expansion/room` (backend/app/expansion_view/routes.py). */
import { DEFAULT_SESSION_ID } from 'app/session/api/session';
import { API_BASE } from 'app/constants';

export type ExpansionPartId = 'generation' | 'renewables' | 'storage' | 'network';
/** An asset whose size a run chooses. `most` and `room` null: no limit. `unit`: of `size`, `least`, `most` and `room`. */
export interface ExpansionCandidate {
  part: ExpansionPartId; component: string; name: string; carrier: string; bus: string; column: string; unit: string;
  size: number; least: number; most: number | null; room: number | null;
  /** MW of electric output per unit of size, as the totals count it; null: no total counts it. */
  electricPerUnit: number | null;
}
/** MW. `left`: of the project itself; `room`: what the totals leave as well. */
export interface ExpansionProject { part: ExpansionPartId; project: string; carrier: string; bus: string; most: number; used: number; left: number; room: number }
export interface ExpansionLine { part: ExpansionPartId; line: string; component: string; stated: number; most: number; added: number; left: number }
export interface ExpansionRoom {
  year: number | null; parts: { id: ExpansionPartId; label: string; carriers: string }[];
  candidates: ExpansionCandidate[]; projects: ExpansionProject[]; lines: ExpansionLine[];
  /** `row`: place in the sheet, from 1 for a limit and from 0 for a carrier. */
  limits: { row: number }[];
  /** Carriers a new limit can name. */
  limitCarriers: string[];
  growth: { row: number; carrier: string }[]; notes: string[];
}

export async function ask<T>(path: string, body: Record<string, unknown>): Promise<T> {
  const resp = await fetch(`${API_BASE}${path}`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ sessionId: DEFAULT_SESSION_ID, ...body }),
  });
  if (resp.ok) return resp.json() as Promise<T>;
  let detail: unknown = resp.statusText;
  try { detail = (await resp.json())?.detail ?? detail; } catch { /* no JSON body */ }
  throw new Error(typeof detail === 'string' ? detail : JSON.stringify(detail));
}

export const getExpansionRoom = (part: ExpansionPartId, year: number | null) => ask<ExpansionRoom>('/api/expansion/room', { part, year });
