/** The list of the stored runs (`GET /api/runs`), for the pickers of a run. */
import { API_BASE } from 'app/constants';

/** The slice of `/api/runs` metadata the run picker needs. */
export interface ReportRunOption {
  name: string;
  label?: string;
  savedAt?: string;
  /** Multi-investment-period (pathway) run. Absent on a run stored before the flag existed: read `pathway.enabled`. */
  isPathway?: boolean;
  /** Investment periods of a pathway run (years). */
  pathwayPeriods?: number[];
  pathway?: { enabled?: boolean; periods?: Array<number | { period: number }> } | null;
}

export async function asJson<T>(resp: Response): Promise<T> {
  if (!resp.ok) {
    let detail = `HTTP ${resp.status}`;
    try {
      const body = await resp.json();
      detail = (body && (body.detail as string)) || detail;
    } catch {
      /* non-JSON error body */
    }
    throw new Error(detail);
  }
  return (await resp.json()) as T;
}

export async function fetchReportRuns(): Promise<ReportRunOption[]> {
  const resp = await fetch(`${API_BASE}/api/runs`);
  const body = await asJson<{ runs: ReportRunOption[] }>(resp);
  return body.runs;
}
