/** The statement of a market run (backend/market/market/companies/market_ledger/routes.py). */
import { getMarket } from 'market/structure/stages/market_clock/api';

export interface Balances { cash: number | null; debt: number | null }

export interface Statement {
  actor: string;
  members: string[];
  /** Amounts by reason, in the model's currency. */
  received: Record<string, number>;
  paid: Record<string, number>;
  net: number;
  opening: Balances;
  closing: Balances;
  /** Change of cash less change of debt less the payments: 0 when the books are right, null without a cash account. */
  unexplained: number | null;
}

/** `fixed_cost_ends`: currency per year. */
export interface Retired { asset: string; actor: string; mw: number; rule: string; fixed_cost_ends: number }

export interface YearStatements {
  run: string;
  years: number[];
  year: number | null;
  closed: boolean;
  actors: Statement[];
  parents: Statement[];
  /** Plants that closed in the year. */
  retired?: Retired[];
  /** Why the statements are not whole, when a stage they need did not run. */
  note: string | null;
}

export const getStatements = (run: string, year: number | undefined) =>
  getMarket<YearStatements>(`/runs/${encodeURIComponent(run)}/statement`, { year });
