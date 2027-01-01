/** Choosing the rules of the companies: `/api/market/rules/companies` (backend/market/market/rules/rules_routes.py). Nothing is written there. */
import { API_BASE } from 'app/constants';
import { answer } from 'app/market_cards/api';
import type { Row } from 'app/market_cards/sheetRows';
import { DEFAULT_SESSION_ID } from 'app/session/api/session';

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

/** What the rules ask and lack, for the sheets as they are here: an edit may still be on its way to the session. */
export const getCompanyRules = (sheets: Record<string, readonly Row[]>) => fetch(`${API_BASE}/api/market/rules/companies`, {
  method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ sessionId: DEFAULT_SESSION_ID, sheets }),
}).then((r) => answer<CompanyRules>(r));
