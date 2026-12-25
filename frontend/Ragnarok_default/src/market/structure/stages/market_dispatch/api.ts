/** One day of the market: `POST /api/market/dispatch` (backend/market/structure/stages/market_dispatch/routes.py), and the same tables of a stored run. */
import { DEFAULT_SESSION_ID } from 'app/session/api/session';
import { API_BASE } from 'app/constants';

/** MW of an asset in one hour: without the grid (`market_mw`, not there for an optimised ST) and with it (`mw`). Charging is below 0. */
export interface DispatchRow {
  asset: string; snapshot: string; market_mw?: number | null; mw: number; available_mw?: number; cost?: number; commitment_cost?: number; rule?: string | null;
  /** The price it was dispatched by (currency/MWh) and the MW it offered. */
  offer_price?: number; offer_mw?: number;
  /** MW it could give and did not sell: for its price, or for the grid. */
  refused_price_mw?: number; refused_grid_mw?: number;
}
export interface PriceRow { name: string; place?: string | null; snapshot: string; value: number; set_by?: string | null }
/** What was missing: load at a bus, a reserve, or a must-run rule. */
export interface ShortageRow { what: string; name: string; snapshot: string; market: number; actual: number; unit: string; value?: number | null }
export interface DayTables { dispatch: DispatchRow[]; prices: PriceRow[]; shortage: ShortageRow[] }

export interface DayCost { energy: number; commitment: number; shortage: number; rules: number; total: number }
export interface TriedDay {
  day: string;
  price_rule: 'uniform' | 'zonal';
  tables: DayTables;
  costs: { market: DayCost; actual: DayCost };
  /** What the must-run rules add to the day; null when there are none. */
  rule_cost: number | null;
  notes: string[];
}

async function answer<T>(resp: Response): Promise<T> {
  if (!resp.ok) {
    let detail: unknown = resp.statusText;
    try { detail = (await resp.json())?.detail ?? detail; } catch { /* no JSON body */ }
    throw new Error(typeof detail === 'string' ? detail : JSON.stringify(detail));
  }
  return resp.json() as Promise<T>;
}

/** Solve a day of the model as it is. Nothing is saved. */
export const tryDay = (day: string, policy: string): Promise<TriedDay> =>
  fetch(`${API_BASE}/api/market/dispatch`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ sessionId: DEFAULT_SESSION_ID, day, policy, compareRules: true }),
  }).then((r) => answer<TriedDay>(r));

interface Page { total: number; offset: number; rows: object[] }

/** All rows of a table of a run between two snapshots. */
async function rowsOf<T>(run: string, table: string, since: string, until: string): Promise<T[]> {
  const out: object[] = [];
  for (;;) {
    const query = new URLSearchParams({ table, since, until, offset: String(out.length) });
    const page = await fetch(`${API_BASE}/api/market/runs/${encodeURIComponent(run)}/table?${query}`).then((r) => answer<Page>(r));
    out.push(...page.rows);
    if (page.rows.length === 0 || out.length >= page.total) return out as T[];
  }
}

export async function dayOfRun(run: string, since: string, until: string): Promise<DayTables> {
  const [dispatch, prices, shortage] = await Promise.all([
    rowsOf<DispatchRow>(run, 'dispatch', since, until), rowsOf<PriceRow>(run, 'prices', since, until), rowsOf<ShortageRow>(run, 'shortage', since, until),
  ]);
  return { dispatch, prices, shortage };
}
