/** The price a yearly decision can expect from costs and the market structure: `POST /api/market/price-outlook` (backend/market/structure/stages/market_price_outlook/routes.py). */
import { DEFAULT_SESSION_ID } from 'app/session/api/session';
import { API_BASE } from 'app/constants';

/** `place`: the bus of a zonal price; null = one price for all. Prices in currency/MWh. */
export interface PlacePrice { place: string | null; mean: number; lowest: number; highest: number; hours: number }
export interface TimePrice { place: string | null; time: string; mean: number }
/** The plant that sets the price in a share of the hours; `shortage`; '' = none was found. */
export interface PriceSetter { place: string | null; asset: string; carrier: string; hours: number; share: number; mean: number }
export interface Technology {
  carrier: string; mw: number; available_mwh: number; sold_mwh: number; output_mwh: number;
  /** Null: nothing was available, or nothing was sold. */
  sold_share: number | null; curtailed_share: number | null;
}
export interface OutlookYear {
  year: number; projects: string[]; days: number;
  prices: PlacePrice[]; by_time: TimePrice[]; set_by: PriceSetter[]; technologies: Technology[]; shortage_mwh: number;
}
export interface ProjectPrice { project: string; actor: string; start_year: number; needed_price?: number; expected_price?: number; buildable_mw?: number }
export interface PriceOutlook { decided: number; policy: string; years: OutlookYear[]; projects: ProjectPrice[]; notes: string[]; seconds: number }

/** Dispatch the years ahead at cost. Nothing is saved. `years` empty: the start-up years of the projects. */
export async function getPriceOutlook(year: number, years: number[]): Promise<PriceOutlook> {
  const resp = await fetch(`${API_BASE}/api/market/price-outlook`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ sessionId: DEFAULT_SESSION_ID, year, years }),
  });
  if (!resp.ok) {
    let detail: unknown = resp.statusText;
    try { detail = (await resp.json())?.detail ?? detail; } catch { /* no JSON body */ }
    throw new Error(typeof detail === 'string' ? detail : JSON.stringify(detail));
  }
  return resp.json() as Promise<PriceOutlook>;
}
