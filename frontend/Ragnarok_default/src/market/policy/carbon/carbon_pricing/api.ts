/**
 * Carbon-pricing module (backend/market/policy/carbon/carbon_pricing): what it sends PyPSA, previewed. The browser only displays the server's table; it computes nothing.
 */
import { API_BASE } from 'app/constants';

async function call<T>(path: string, body?: unknown): Promise<T> {
  const resp = await fetch(`${API_BASE}${path}`, body === undefined ? undefined : {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  });
  if (!resp.ok) {
    let detail = resp.statusText;
    try { detail = (await resp.json())?.detail ?? detail; } catch { /* non-JSON */ }
    throw new Error(`${resp.status}: ${detail}`);
  }
  return resp.json() as Promise<T>;
}

export interface CarbonPreviewRow { generator: string; carrier: string; co2PerMWhFuel: number; adderMean: number; adderMax: number }
export interface CarbonPreview { active: boolean; priceMin: number; priceMax: number; generators: CarbonPreviewRow[]; basis: string }

export function previewCarbonPrice(carbonPrice: number, carbonPriceSchedule: { year: number; price: number }[]): Promise<CarbonPreview> {
  return call<CarbonPreview>('/api/carbon-price/preview', { carbonPrice, carbonPriceSchedule });
}

/** One schedule of the model's carbon library (`RAGNAROK_CarbonSchedules`). */
export interface ServerCarbonSchedule { id: string; name: string; schedule: { year: number; price: number }[] }

/** `GET /api/scenarios/carbon-schedules`: the carbon library stored in the session workbook. */
export async function getServerCarbonSchedules(sessionId: string): Promise<ServerCarbonSchedule[]> {
  const resp = await fetch(`${API_BASE}/api/scenarios/carbon-schedules?session_id=${encodeURIComponent(sessionId)}`);
  if (!resp.ok) {
    let detail = resp.statusText;
    try { detail = (await resp.json())?.detail ?? detail; } catch { /* non-JSON */ }
    throw new Error(`${resp.status}: ${detail}`);
  }
  return ((await resp.json()) as { schedules: ServerCarbonSchedule[] }).schedules;
}
