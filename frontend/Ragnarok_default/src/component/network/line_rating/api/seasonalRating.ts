/** P18 — `POST /api/transform/seasonal-rating` (the rule of PyPSA `Lines.apply_seasonal_rating`). The server writes the values, through the log of the network. */
import { PLACE_SESSION } from 'app/place/session';
import { API_BASE } from 'app/constants';
import type { GridRow } from 'app/types';

/** MVA by season, or by month ('1' to '12'). */
export type LineRating = { summer: number; winter: number } | Record<string, number>;

export interface SeasonalRatingResponse {
  model: Record<string, GridRow[]>;
  lines: string[];
  summerMonths: number[];
  compose: boolean;
  snapshots: number;
}

export async function postSeasonalRating(
  ratings: Record<string, LineRating>,
  summerMonths: number[],
  compose: boolean,
  mode: 'replace' | 'add',
  sessionId: string = PLACE_SESSION,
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
