/** The value of the flexible demand of a stored run (`POST /api/procurement/flexibility`, backend/component/demand/flexible/routes_value.py), and the names of the runs. */
import { API_BASE } from 'app/constants';
import { SESSION_HEADER } from 'app/session/api/session';

export interface FlexibilityRequest {
  run: string;
  /** The same run with the other choice of `flexDemandFixed`; blank: no value to the system. */
  compareRun?: string;
  /** Empty: the loads and work that have flexible demand resources. */
  loads: string[];
}

/** A bill, in the currency of the run. */
export interface FlexibilityBill {
  energyMWh: number;
  energyCost: number;
  flexibilityCost: number;
  totalCost: number;
  averageCost: number | null;
  peakMW: number;
  notServedMWh: number;
  movedMWh: number;
}

export interface FlexibilityCase {
  price: 'single' | 'lmp';
  without: FlexibilityBill;
  with: FlexibilityBill;
  value: number;
  valuePct: number | null;
  /** What the schedule made for the single price saves at the prices of the buses. */
  valueAtLmp?: number;
}

export interface FlexibilityResult {
  run: string;
  currency: string;
  buys: string[];
  hours: number;
  cases: FlexibilityCase[];
  system: { without: { totalCost: number; averagePrice: number | null }; with: { totalCost: number; averagePrice: number | null }; value: number } | null;
  /** By snapshot: `singlePrice`, `without` and one column for each price, `single` and `lmp` (MW). */
  series: Array<{ snapshot: string } & Record<string, number | string>>;
  notes: string[];
}

export async function flexibilityValue(req: FlexibilityRequest): Promise<FlexibilityResult> {
  const resp = await fetch(`${API_BASE}/api/procurement/flexibility`, {
    method: 'POST', headers: { 'Content-Type': 'application/json', ...SESSION_HEADER }, body: JSON.stringify(req),
  });
  if (!resp.ok) {
    let detail = resp.statusText;
    try { detail = (await resp.json())?.detail ?? detail; } catch { /* non-JSON body */ }
    throw new Error(`Value of flexible demand failed (${resp.status}): ${detail}`);
  }
  return resp.json() as Promise<FlexibilityResult>;
}

/** Names of the stored runs, newest first as the server lists them. */
export async function storedRunNames(): Promise<string[]> {
  const resp = await fetch(`${API_BASE}/api/runs`);
  if (!resp.ok) throw new Error(`The stored runs could not be listed (${resp.status}).`);
  return ((await resp.json()).runs ?? []).map((r: { name: string }) => r.name);
}
