/** Finance of candidate projects and policies side by side: `POST /api/market/project-finance/compare`. */
import { DEFAULT_SESSION_ID } from 'features/core/session/api/session';
import { API_BASE } from 'lib/constants';

export interface FinanceNumbers {
  needed_price: number;
  expected_price: number | null;
  wacc_after_tax: number | null;
  debt_share: number;
  debt_limited_by: 'share' | 'dscr' | 'none';
  yearly_cost: number;
}

export interface Move { from: number | null; to: number | null; change: number | null }

/** What one instrument, or a whole policy, changes against the case without a policy. */
export interface PolicyStep {
  items: Array<{ item: string; from: number; to: number; change: number; unit: string }>;
  results: Record<'wacc_after_tax' | 'needed_price' | 'debt_share', Move> & Record<string, Move>;
}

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
}

export interface ProjectResult {
  project: string;
  actor: string;
  equity_return: number;
  base: FinanceNumbers;
  policies: PolicyResult[];
}

export interface PolicyComparison {
  year: number;
  money: { terms: 'real' | 'nominal' };
  projects: ProjectResult[];
}

/** All projects the actor may build and all policies of the model, decided in `year`. */
export async function comparePolicies(year: number, actor: string): Promise<PolicyComparison> {
  const resp = await fetch(`${API_BASE}/api/market/project-finance/compare`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ sessionId: DEFAULT_SESSION_ID, year, actor: actor || null }),
  });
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
