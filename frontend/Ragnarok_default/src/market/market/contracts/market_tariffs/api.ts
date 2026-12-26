/** Grid finance, tariffs that follow cost and refunds: `/api/market/tariffs` (backend/market/market/contracts/market_tariffs/routes.py), and what a run found of them. */
import { getMarket } from 'market/structure/stages/market_clock/api';
import { ask, type Kind, type Plan, type Sheet, type Sheets } from '../market_contracts/api';
import type { Row } from 'market/market/rules/market_rules/ruleEdits';

export interface Tariffs {
  year: number | null;
  policy: string;
  names: Record<string, string[]>;
  problems: string[];
  notes: string[];
  sheets: Sheet[];
  /** Ids of the formulas behind them. */
  formulas: string[];
}

export const getTariffs = (sheets: Sheets, year: number | null, policy: string) => ask<Tariffs>('/tariffs', { sheets, year, policy });
/** A choice as edits of its sheet, the same that the MCP tools make. */
export const planTariff = (sheets: Sheets, kind: Kind, choice: Record<string, unknown>) => ask<Plan>('/tariffs/plan', { sheets, kind, choice });
/** The state tables of a run now; those with a row per year hold every year that is done. */
export const getState = (run: string) => getMarket<{ tables: Record<string, Row[]> }>(`/runs/${encodeURIComponent(run)}/state`).then((r) => r.tables);
