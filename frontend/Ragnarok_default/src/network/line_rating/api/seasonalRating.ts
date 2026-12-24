/** P18 — `POST /api/transform/seasonal-rating` (the rule of PyPSA `Lines.apply_seasonal_rating`). The server writes the values, through the log of the network. */
import { API_BASE } from 'app/constants';
import { DEFAULT_SESSION_ID } from 'app/session/api/session';
import type { GridRow } from 'app/types';

export interface SeasonalRatingResponse {
  model: Record<string, GridRow[]>;
  lines: string[];
  summerMonths: number[];
  compose: boolean;
  snapshots: number;
}

export async function postSeasonalRating(
  ratings: Record<string, { summer: number; winter: number }>,
  summerMonths: number[],
  compose: boolean,
  mode: 'replace' | 'add',
  sessionId: string = DEFAULT_SESSION_ID,
): Promise<SeasonalRatingResponse> {
  const resp = await fetch(`${API_BASE}/api/transform/seasonal-rating`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ sessionId, ratings, summerMonths, compose, mode }),
  });
  if (!resp.ok) {
    let detail = '';
    try { detail = (await resp.json()).detail ?? ''; } catch { /* non-JSON body */ }
    throw new Error(detail || `Seasonal rating failed (HTTP ${resp.status})`);
  }
  return resp.json();
}
