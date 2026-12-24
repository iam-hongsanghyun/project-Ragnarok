/** Choosing the rules of the market and of its companies: `/api/market/rules` (backend/app/market/market_rules/market_routes.py, rules_routes.py). Nothing is written there. */
import { API_BASE } from 'lib/constants';
import { DEFAULT_SESSION_ID } from 'features/core/session/api/session';
import type { Row } from './ruleEdits';

/** A name `RAGNAROK_SimMarket` may hold (backend/app/market/exchange/market_names.json). */
export interface MarketName {
  name: string;
  group: string;
  kind: 'choice' | 'yesno' | 'number' | 'whole' | 'text';
  unit: string;
  about: string;
  /** `yes`: no run starts without it. */
  need?: string;
  /** When else it must be stated. */
  when?: string;
  /** What holds without a row. */
  unstated?: string;
  choices?: { value: string; about: string }[];
  least?: number;
  most?: number;
  above?: number;
  below?: number;
  from?: 'actors' | 'bus_columns' | 'carriers';
  many?: boolean;
  /** Of a reserve item: whether a named product has it too, or only a named product has it. */
  product?: 'only' | 'never';
}
export interface MarketNames { groups: { group: string; title: string }[]; names: MarketName[] }

/** A value a rule asks the user for. `unit`: those it may be in. `many`: a list, `name/1`, `name/2`, ... */
export interface Asked { name: string; unit: string[]; many: boolean; about: string }
export interface Rule {
  rule: string;
  decision: string;
  about: string;
  source: string;
  values: Asked[];
  reads: { kind: string; name: string; unit: string; table: string; about: string }[];
}
export interface CompanyRules {
  connected: boolean;
  why: string | null;
  decisions: { stage: string; decision: string }[];
  rules: Rule[];
  missing: string[];
}

async function answer<T>(resp: Response): Promise<T> {
  if (resp.ok) return resp.json() as Promise<T>;
  let detail: unknown = resp.statusText;
  try { detail = (await resp.json())?.detail ?? detail; } catch { /* no JSON body */ }
  throw new Error(typeof detail === 'string' ? detail : JSON.stringify(detail));
}

export const getMarketNames = () => fetch(`${API_BASE}/api/market/rules?session_id=${encodeURIComponent(DEFAULT_SESSION_ID)}`).then((r) => answer<MarketNames>(r));

/** What the rules ask and lack, for the sheets as they are here: an edit may still be on its way to the session. */
export const getCompanyRules = (sheets: Record<string, readonly Row[]>) => fetch(`${API_BASE}/api/market/rules/companies`, {
  method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ sessionId: DEFAULT_SESSION_ID, sheets }),
}).then((r) => answer<CompanyRules>(r));
