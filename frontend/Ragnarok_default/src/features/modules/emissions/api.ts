/**
 * Pollutant rules (backend/app/modules/emissions/routes.py): SOx, NOx, dust and others next to CO2.
 *
 *  - `POST /api/pollutants/set`: write the rows of the three sheets; a wrong row is refused with its reason.
 *  - `POST /api/pollutants/preview`: per generator the emission a run would use, and who is not counted.
 *
 * Both work on the SESSION workbook; the caller pushes the browser's working model first and reloads it after a write.
 */
import { API_BASE } from 'lib/constants';
import { DEFAULT_SESSION_ID } from 'features/core/session/api/session';

export type RuleRow = Record<string, string | number | null>;

export interface PollutantRules {
  pollutants: RuleRow[];
  factors: RuleRow[];
  abatement: RuleRow[];
}

export interface PollutantPreview {
  pollutants: {
    name: string;
    /** `[year, value]`, year 0 = always. */
    prices: [number, number][];
    limits: [number, number][];
    notCounted: string[];
    generators: { name: string; carrier: string; kgPerMwh: number; removedKgPerMwh: number }[];
    /** The limits in tonnes of the model's own horizon. */
    horizonLimits: { name: string; tonnes: number }[];
  }[];
  notes: string[];
}

async function post<T>(path: string, body: object): Promise<T> {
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

/** Replace the three sheets. */
export const savePollutantRules = (rules: PollutantRules) =>
  post<PollutantRules & { sheetsWritten: string[] }>('/api/pollutants/set', { ...rules, replace: true });

export const previewPollutants = () => post<PollutantPreview>('/api/pollutants/preview', {});
