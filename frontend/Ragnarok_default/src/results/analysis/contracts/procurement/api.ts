/**
 * Procurement portfolio optimizer (PP2) — API client.
 *
 * Posts a price series + contract volume + instrument menu to the backend,
 * which bootstraps price scenarios and returns the CVaR-constrained optimal
 * hedging mix plus the cost-vs-risk efficient frontier.
 */
import { API_BASE } from 'app/constants';
import { SESSION_HEADER } from 'app/session/api/session';

/** Any other contract. MW below 0 = sold. */
export interface OtherInstrument {
  name: string;
  kind: 'swap' | 'cap' | 'floor';
  strike: number | null;
  /** Paid for each MWh of the profile; a cap or a floor needs one. */
  premium: number | null;
  minMw: number;
  maxMw: number | null;
  /** 24 factors by hour of the day, or one for each price; absent = all hours. */
  profile?: number[];
}

export interface ProcurementInstruments {
  ppa: { enabled: boolean; strike: number | null; maxMw: number | null };
  forward: { enabled: boolean; price: number | null; maxMw: number | null };
  retail: { enabled: boolean; price: number | null };
}

export interface ProcurementRequest {
  prices: number[];
  /** Hours that each price stands for; absent = 1. */
  hours?: number[];
  /** Contract volume — a flat MW or a per-hour profile aligned to `prices`. */
  loadMw: number | number[];
  ppa: ProcurementInstruments['ppa'];
  forward: ProcurementInstruments['forward'];
  retail: ProcurementInstruments['retail'];
  others?: OtherInstrument[];
  alpha: number;
  cvarBudget?: number | null;
  bootstrap?: number;
  blockHours?: number;
  seed?: number;
  stress?: { label: string; multiplier: number; adder?: number }[];
  frontierPoints?: number;
}

export interface ProcurementPortfolio {
  mix: Record<string, number>;
  expectedCost: number;
  cvar: number;
  worstCost: number;
  bestCost: number;
  note?: string;
}

export interface ProcurementFrontierPoint extends ProcurementPortfolio {
  budget: number;
}

export interface ProcurementResult {
  alpha: number;
  currency: string;
  instrumentNames: string[];
  baseline: { expectedCost: number; cvar: number; worstCost: number };
  optimal: ProcurementPortfolio | null;
  frontier: ProcurementFrontierPoint[];
  scenarioCosts: number[];
  riskRange: { minCvar: number; maxCvar: number };
  scenarioCount: number;
  horizonHours: number;
  stressLabels: string[];
  notes?: string[];
  error?: string;
}

async function post<T>(path: string, body: unknown, what: string): Promise<T> {
  const resp = await fetch(`${API_BASE}${path}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', ...SESSION_HEADER },
    body: JSON.stringify(body),
  });
  if (!resp.ok) {
    let detail = resp.statusText;
    try {
      detail = (await resp.json())?.detail ?? detail;
    } catch {
      /* non-JSON body */
    }
    throw new Error(`${what} failed (${resp.status}): ${detail}`);
  }
  return resp.json();
}

export function optimizeProcurement(req: ProcurementRequest): Promise<ProcurementResult> {
  return post('/api/procurement/optimize', req, 'Procurement optimize');
}

// ── the value of flexible demand ────────────────────────────────────────────

export interface FlexibilityRequest {
  run: string;
  /** The same run with the other choice of `flexDemandFixed`; blank: no value to the system. */
  compareRun?: string;
  /** Empty: the loads and work that have flexible demand resources. */
  loads: string[];
  contract: { strike: number | null; mw: number | null; generator: string; excessShare: number | null; unmatchedPrice: number | null };
}

/** A bill, in the currency of the run. */
export interface FlexibilityBill {
  energyMWh: number;
  energyCost: number;
  contractCost: number;
  unmatchedCost: number;
  flexibilityCost: number;
  totalCost: number;
  averageCost: number | null;
  peakMW: number;
  notServedMWh: number;
  movedMWh: number;
  /** Shares of the demand, 0 to 1; only with a contract. */
  matchedByHour?: number;
  matchedOverRun?: number;
}

export interface FlexibilityCase {
  price: 'single' | 'lmp';
  form: 'spot' | 'ppa' | 'matched';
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
  /** By snapshot: `singlePrice`, `contractMW`, `without` and one column `<price>:<form>` for each case (MW). */
  series: Array<{ snapshot: string } & Record<string, number | string>>;
  notes: string[];
}

export function flexibilityValue(req: FlexibilityRequest): Promise<FlexibilityResult> {
  return post('/api/procurement/flexibility', req, 'Value of flexible demand');
}

/** Names of the stored runs, newest first as the server lists them. */
export async function storedRunNames(): Promise<string[]> {
  const resp = await fetch(`${API_BASE}/api/runs`);
  if (!resp.ok) throw new Error(`The stored runs could not be listed (${resp.status}).`);
  return ((await resp.json()).runs ?? []).map((r: { name: string }) => r.name);
}
