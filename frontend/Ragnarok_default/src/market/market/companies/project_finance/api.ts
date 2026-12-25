/** Finance of candidate projects and policies side by side: `POST /api/market/project-finance/compare`, and the formulas behind it. */
import { DEFAULT_SESSION_ID } from 'app/session/api/session';
import { API_BASE } from 'app/constants';

export interface FinanceNumbers {
  needed_price: number;
  expected_price: number | null;
  wacc_after_tax: number | null;
  debt_share: number;
  debt_limited_by: 'share' | 'dscr' | 'none';
  yearly_cost: number;
  loan_rate?: number | null;
  lowest_dscr?: number | null;
}

/** The steps from risk to the loan rate, means over the years with debt service. `null` where the loan terms are stated. */
export interface FromRisk {
  cv: number | null;
  shortfall_chance: number | null;
  accepted_shortfall: number | null;
  default_rate: number;
  spread: number;
  market_loan_rate: number;
  /** The lowest of the years. */
  dscr: number | null;
}

/** Outlays of others per MW, worth on the start-up day at the payer's own rate. Below 0 = income of the payer. */
export interface WhoPays {
  rate: number | null;
  items: Array<{ item: string; payer: string; value: number }>;
  total: number | null;
  total_with_risk_price: number | null;
  missing: string | null;
}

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

export interface Move { from: number | null; to: number | null; change: number | null }

/** What one instrument, or a whole policy, changes against the case compared with. */
export interface PolicyStep {
  items: Array<{ item: string; from: number; to: number; change: number; unit: string }>;
  results: Record<'wacc_after_tax' | 'needed_price' | 'debt_share', Move> & Record<string, Move>;
}

/** What carbon costs a MW in a year of operation, as paid; prices in currency/t in the money of the costs. */
export interface CarbonYear {
  year: number; price: number; floor: number | null; allowance_price: number; top_up: number; emissions_t: number; free_t: number; sells_surplus: boolean; cost: number;
}

/** From risk to the required return of equity: `equity_return` = `risk_free_rate` + `equity_risk_price` x `equity_volatility`, over the years named by `years`. `loan_base_rate` is the other rate and no part of it. */
export interface EquityRisk { equity_return: number; risk_free_rate: number; loan_base_rate: number; equity_risk_price: number; equity_volatility: number; years: 'operating' | 'first' | 'loan' }

export interface PolicyResult {
  policy: string;
  numbers: FinanceNumbers;
  /** Worth on the start-up day, currency per MW. */
  public_money: Record<string, number>;
  alone: Array<PolicyStep & { instrument: string }>;
  together: PolicyStep;
  interaction: { wacc_after_tax?: number; needed_price?: number };
  not_used_here: string[];
  notes: string[];
  from_risk?: FromRisk | null;
  /** Only where the required return of equity follows from risk. */
  equity_risk?: EquityRisk;
  who_pays?: WhoPays;
  /** Only where the policy has more than a carbon price. */
  carbon?: CarbonYear[];
  /** Ids in the registry. */
  formulas?: string[];
}

export interface ProjectResult {
  project: string;
  actor: string;
  equity_return: number;
  base: FinanceNumbers;
  policies: PolicyResult[];
  base_from_risk?: FromRisk | null;
  base_equity_risk?: EquityRisk;
  base_who_pays?: WhoPays;
  base_carbon?: CarbonYear[];
  base_notes?: string[];
  formulas?: string[];
}

export interface PolicyComparison {
  year: number;
  /** The policy compared with; blank = no policy. */
  against?: string;
  money: { terms: 'real' | 'nominal' };
  projects: ProjectResult[];
}

/** All projects the actor may build and all policies of the model (or `policies`), decided in `year`, each against the policy `against` or none. */
export function comparePolicies(year: number, actor: string, against: string, policies: readonly string[] = []): Promise<PolicyComparison> {
  return answer('/compare', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ sessionId: DEFAULT_SESSION_ID, year, actor: actor || null, against, policies }),
  });
}

/** Every formula with its kind, meaning and references. */
export function getFormulas(): Promise<FormulaRegistry> {
  return answer('/formulas');
}

async function answer<T>(path: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(`${API_BASE}/api/market/project-finance${path}`, init);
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
