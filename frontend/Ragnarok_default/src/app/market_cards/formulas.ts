/** The formulas of the market and of finance with what supports them (backend/market/market/companies/project_finance). */
import { getMarket } from './api';

export interface Reference { authors: string; year: number | string | null; title: string; in: string; doi: string | null; url: string; seen: string; supports: string }

export interface Formula {
  id: string;
  name: string;
  formula: string;
  says: string;
  kind: string;
  symbols: string;
  references: Reference[];
  no_reference: string | null;
}

export interface FormulaRegistry { kinds: Record<string, string>; seen: Record<string, string>; formulas: Formula[] }

/** Every formula with its kind, meaning and references. */
export const getFormulas = (): Promise<FormulaRegistry> => getMarket('/project-finance/formulas');
