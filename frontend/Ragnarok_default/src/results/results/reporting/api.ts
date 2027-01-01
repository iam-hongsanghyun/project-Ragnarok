/**
 * Reports API client — `/api/reports/*` plus the run list the picker needs.
 *
 * Same conventions as `app/session/api/session.ts`: raw fetch, `API_BASE` prefix,
 * FastAPI `{detail}` error envelope surfaced as an Error message.
 */
import { API_BASE } from 'app/constants';
import { asJson } from 'app/session/api/runs';
import type {
  ReportDocumentPayload,
  ReportPerspective,
} from 'results/results/reporting/logic/types';

export async function fetchReportPerspectives(): Promise<ReportPerspective[]> {
  const resp = await fetch(`${API_BASE}/api/reports/perspectives`);
  const body = await asJson<{ perspectives: ReportPerspective[] }>(resp);
  return body.perspectives;
}

export async function fetchReport(
  runName: string,
  perspective: string,
  /** Runs to put beside this one, for the perspectives that compare. */
  compare: string[] = [],
): Promise<ReportDocumentPayload> {
  const resp = await fetch(
    `${API_BASE}/api/reports/${encodeURIComponent(runName)}/${encodeURIComponent(perspective)}${compare.length ? `?compare=${compare.map(encodeURIComponent).join(',')}` : ''}`,
  );
  return asJson<ReportDocumentPayload>(resp);
}
