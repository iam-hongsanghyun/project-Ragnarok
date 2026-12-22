/** API of the auction rows (offers, blocks, limits between zones, reserve offers). The server checks them; nothing is computed here. */
import { API_BASE } from 'lib/constants';
import { DEFAULT_SESSION_ID } from 'features/core/session/api/session';

export type AuctionRow = Record<string, string | number | null>;
export type AuctionList = 'offers' | 'blocks' | 'limits' | 'reserves';

/** Replace the four sheets of the session workbook; a wrong row is refused with its reason and nothing is written. */
export async function saveAuctionInputs(rows: Record<AuctionList, AuctionRow[]>): Promise<Record<AuctionList, AuctionRow[]>> {
  const resp = await fetch(`${API_BASE}/api/market/auction-inputs/set`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ sessionId: DEFAULT_SESSION_ID, ...rows, replace: true }),
  });
  if (!resp.ok) {
    let detail = resp.statusText;
    try { detail = (await resp.json())?.detail ?? detail; } catch { /* non-JSON */ }
    throw new Error(detail);
  }
  return resp.json() as Promise<Record<AuctionList, AuctionRow[]>>;
}
