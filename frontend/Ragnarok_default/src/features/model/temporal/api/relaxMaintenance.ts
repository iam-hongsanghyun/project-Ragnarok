/**
 * Relax-maintenance step (backend/app/model/temporal/routes_outages.py): a visible workbook step with a preview.
 *
 *  - `POST /api/model/relax-maintenance`: `maintainable` False on every generator / link / process (the Force-LP companion).
 *
 * It reads the SESSION workbook; the caller pushes the browser's working model first and reloads it after an apply.
 */
import { API_BASE } from 'lib/constants';
import { DEFAULT_SESSION_ID } from 'features/core/session/api/session';

async function post<T>(path: string, body: Record<string, unknown>): Promise<T> {
  const resp = await fetch(`${API_BASE}${path}`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ sessionId: DEFAULT_SESSION_ID, ...body }),
  });
  if (!resp.ok) {
    let detail = resp.statusText;
    try { detail = (await resp.json())?.detail ?? detail; } catch { /* non-JSON */ }
    throw new Error(detail);
  }
  return resp.json() as Promise<T>;
}

export interface RelaxMaintenanceResult {
  changed: { sheet: string; name: string }[];
  sheetsWritten: string[];
  applied: boolean;
}

/** `apply: false` previews: lists what would change and writes nothing. */
export const relaxMaintenance = (apply: boolean) =>
  post<RelaxMaintenanceResult>('/api/model/relax-maintenance', { apply });
