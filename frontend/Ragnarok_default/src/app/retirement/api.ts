/** The units of each part of the system and whether they may retire: `POST /api/retirement/units` (backend/app/retirement_view/routes.py). */
import type { RetirementConfig, RetirementPartId } from 'app/types';
import { DEFAULT_SESSION_ID } from 'app/session/api/session';
import { API_BASE } from 'app/constants';

export interface RetirementUnitRow {
  part: RetirementPartId; component: string; name: string; carrier: string; mw: number; buildYear: number | null; lifetime: number | null;
  /** First year without the unit; null: no build_year, or no end. */
  endYear: number | null;
  thereInYear: boolean | null;
  /** Currency per MW and year, from `costColumn`; null: none is stated. */
  fixedCostPerMwYear: number | null; costColumn: string | null;
  canRetire: boolean | null; mayRetire: boolean; reason: string | null;
}
export interface RetirementPartInfo { id: RetirementPartId; label: string; carriers: string; count: number; mw: number; mayRetireMw: number }
export interface RetirementUnits { parts: RetirementPartInfo[]; units: RetirementUnitRow[]; note: string }

/** The units of one part with the settings on the screen. */
export async function getRetirementUnits(part: RetirementPartId, retirementConfig: RetirementConfig): Promise<RetirementUnits> {
  const resp = await fetch(`${API_BASE}/api/retirement/units`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ sessionId: DEFAULT_SESSION_ID, part, retirementConfig }),
  });
  if (resp.ok) return resp.json() as Promise<RetirementUnits>;
  let detail: unknown = resp.statusText;
  try { detail = (await resp.json())?.detail ?? detail; } catch { /* no JSON body */ }
  throw new Error(typeof detail === 'string' ? detail : JSON.stringify(detail));
}
