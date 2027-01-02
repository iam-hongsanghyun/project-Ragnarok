/** API of the auction rows (offers, blocks, limits between zones, reserve offers). The server checks them; nothing is computed here. */
import { PLACE_SESSION } from 'app/place/session';
import { API_BASE } from 'app/constants';

export type AuctionRow = Record<string, string | number | null>;
export type AuctionList = 'offers' | 'blocks' | 'limits' | 'reserves';

/** Replace the four sheets of the session workbook; a wrong row is refused with its reason and nothing is written. */
export async function saveAuctionInputs(rows: Record<AuctionList, AuctionRow[]>): Promise<Record<AuctionList, AuctionRow[]>> {
  const resp = await fetch(`${API_BASE}/api/market/auction-inputs/set`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ sessionId: PLACE_SESSION, ...rows, replace: true }),
  });
  if (!resp.ok) {
    let detail = resp.statusText;
    try { detail = (await resp.json())?.detail ?? detail; } catch { /* non-JSON */ }
    throw new Error(detail);
  }
  return resp.json() as Promise<Record<AuctionList, AuctionRow[]>>;
}
