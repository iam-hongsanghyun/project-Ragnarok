/** The three ways side by side, from stored market runs: `POST /api/market/baseline/compare`. */
import { API_BASE } from 'lib/constants';

export type Way = 'whole' | 'yearly' | 'actors';
export type Measure = 'system_cost' | 'running_cost' | 'commitment_cost' | 'old_plants_cost' | 'new_plants_cost' | 'lines_cost' | 'shortage_cost' | 'shortage_mwh'
  | 'emissions_t' | 'curtailment_mwh' | 'price' | 'price_plain' | 'consumer_payments' | 'demand_mwh' | 'lines_mw';
/** One number per measure, and MW and MWh by carrier. */
export type Figures = Partial<Record<Measure, number>>;
export type YearFigures = Figures & { capacity_mw: Record<string, number>; generation_mwh: Record<string, number> };

export interface WayResult { run: string; meaning: string; policy: string; years: Record<string, YearFigures>; total: Figures }
export interface Difference { of: Way; less: Way; meaning: string; years: Record<string, YearFigures>; total: Figures }

export interface WayComparison {
  years: number[];
  ways: Partial<Record<Way, WayResult>>;
  differences: Record<string, Difference>;
  measures: Partial<Record<Measure, { unit: string; meaning: string }>>;
  notes: string[];
}

/** Compare the named runs; a blank name leaves that way out. */
export async function compareWays(runs: Record<Way, string>): Promise<WayComparison> {
  const resp = await fetch(`${API_BASE}/api/market/baseline/compare`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(runs) });
  if (!resp.ok) {
    let detail: unknown = resp.statusText;
    try {
      detail = (await resp.json())?.detail ?? detail;
    } catch {
      /* no JSON body */
    }
    throw new Error(typeof detail === 'string' ? detail : JSON.stringify(detail));
  }
  return resp.json();
}
