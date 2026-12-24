/**
 * Fuel-costs module (backend/market/fuel): the marginal-cost series a run would send, previewed. The browser only
 * displays the server's table; it computes nothing.
 */
import { API_BASE } from 'app/constants';
import { DEFAULT_SESSION_ID } from 'app/session/api/session';
import type { FuelCostsPreview } from 'app/types';

export type { FuelCostParts, FuelCostScenario, FuelCostsPreview, FuelCostsResult, FuelCostUnit } from 'app/types';

export async function previewFuelCosts(
  carbonPrice: number,
  carbonPriceSchedule: { year: number; price: number }[],
  sessionId = 'default',
  stochasticConfig?: unknown,
): Promise<FuelCostsPreview> {
  const resp = await fetch(`${API_BASE}/api/fuel-costs/preview`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ sessionId, carbonPrice, carbonPriceSchedule, ...(stochasticConfig ? { stochasticConfig } : {}) }),
  });
  if (!resp.ok) {
    let detail = resp.statusText;
    try { detail = (await resp.json())?.detail ?? detail; } catch { /* non-JSON */ }
    throw new Error(`${resp.status}: ${detail}`);
  }
  return resp.json() as Promise<FuelCostsPreview>;
}

// ── contracts ──

export type ContractRow = Record<string, string | number | null>;

export interface FuelContractsState {
  contracts: ContractRow[];
  /** What is wrong with the rows; null when a run can use them. */
  problem: string | null;
  /** MWh of fuel for the hours the model has in each year. */
  quantities?: { name: string; carrier: string; year: number | null; quantity: number | null; takeOrPay: number | null }[];
  notes?: string[];
}

async function contractAnswer<T>(resp: Response): Promise<T> {
  if (!resp.ok) {
    let detail = resp.statusText;
    try { detail = (await resp.json())?.detail ?? detail; } catch { /* non-JSON */ }
    throw new Error(detail);
  }
  return resp.json() as Promise<T>;
}

/** Replace the contracts of the session workbook; a wrong row is refused with its reason. */
export const saveFuelContracts = async (contracts: ContractRow[]) =>
  contractAnswer<{ contracts: ContractRow[] }>(await fetch(`${API_BASE}/api/fuel-costs/contracts/set`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ sessionId: DEFAULT_SESSION_ID, contracts, replace: true }),
  }));

/** The contracts with the quantities a run of the model would use. */
export const checkFuelContracts = async () =>
  contractAnswer<FuelContractsState>(await fetch(`${API_BASE}/api/fuel-costs/contracts?session_id=${encodeURIComponent(DEFAULT_SESSION_ID)}&effective=true`));
