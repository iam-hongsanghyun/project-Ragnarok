/**
 * Annual-budgets module (backend/market/policy/limits/annual_budgets): what it sends PyPSA, previewed. The browser only displays
 * the server's table; it computes nothing.
 */
import { API_BASE } from 'app/constants';
import { PLACE_SESSION } from 'app/place/session';

async function call<T>(path: string, body?: object): Promise<T> {
  const resp = await fetch(`${API_BASE}${path}${body === undefined ? `?session_id=${encodeURIComponent(PLACE_SESSION)}` : ''}`, body === undefined ? undefined : {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ sessionId: PLACE_SESSION, ...body }),
  });
  if (!resp.ok) {
    let detail = resp.statusText;
    try { detail = (await resp.json())?.detail ?? detail; } catch { /* non-JSON */ }
    throw new Error(`${resp.status}: ${detail}`);
  }
  return resp.json() as Promise<T>;
}

export interface BudgetRow { component: string; name: string; attribute: string; annual: number; year_hours?: number | string | null }
export interface BudgetTableRow extends BudgetRow { horizonYears: number; value: number; scope: string }
export interface BudgetPreview { table: BudgetTableRow[]; notes: string[] }

export function getAnnualBudgets(): Promise<{ sheet: string; rows: BudgetRow[] }> {
  return call('/api/annual-budgets');
}
export function previewAnnualBudgets(): Promise<BudgetPreview> {
  return call<BudgetPreview>('/api/annual-budgets/preview', {});
}
/** `yearHours`: hours of the year the value is for, "calendar", or "" for 8760. */
export function setAnnualBudget(row: BudgetRow & { yearHours: number | string }): Promise<{ rows: BudgetRow[] }> {
  return call('/api/annual-budgets/set', row);
}
export function applyAnnualBudgets(): Promise<BudgetPreview & { sheetsWritten: string[] }> {
  return call('/api/annual-budgets/apply', {});
}
