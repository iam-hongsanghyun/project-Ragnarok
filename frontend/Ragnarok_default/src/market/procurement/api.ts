/** The tables of a buyer on the server: `/api/procurement/*` (backend/market/procurement/routes.py). */
import { API_BASE } from 'app/constants';
import { DEFAULT_SESSION_ID } from 'app/session/api/session';
import type { Cells, TableId } from './logic/tables';

export interface SeriesSummary { name: string; count: number; min: number | null; max: number | null; mean: number | null }
/** The price of a tariff on the days that are alike: 24 prices (null = no line holds) and how many lines hold in each hour. `years`: first and last year of these prices, where lines state years. */
export interface TariffDay { months: number[]; days: number[]; hours: (number | null)[]; lines: number[]; years?: (number | null)[] }
export interface ProcurementTables {
  sites: Cells[];
  offers: Cells[];
  tariffs: Cells[];
  targets: Cells[];
  programs: Cells[];
  risk: Cells[];
  scenarios: Cells[];
  series: SeriesSummary[];
  tariffByHour: Record<string, TariffDay[]>;
  problems: string[];
  enabled: boolean;
  check?: { ready: boolean; problems: string[]; notes: string[] };
}
export interface NewSite {
  site: string;
  buses?: string;
  load_mw?: number;
  load_series?: number[];
  yearly_mwh?: number;
  load_shape?: string;
}

/** Heat of a site, stated once: as the heat demand, or as the gas its boiler uses today. */
export interface NewHeat {
  site: string;
  use: 'heat' | 'gas';
  mw?: number;
  series?: number[];
  yearly_mwh?: number;
  shape?: string;
  boiler_efficiency?: number;
  boiler_mw?: number;
}

async function answer<T>(resp: Response): Promise<T> {
  if (!resp.ok) {
    let detail: unknown = resp.statusText;
    try { detail = (await resp.json())?.detail ?? detail; } catch { /* non-JSON */ }
    throw new Error(typeof detail === 'string' ? detail : JSON.stringify(detail));
  }
  return resp.json() as Promise<T>;
}
const post = async <T>(path: string, sessionId: string, body: object): Promise<T> => answer<T>(await fetch(`${API_BASE}/api/procurement/${path}`, {
  method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ sessionId, ...body }),
}));

/** The stored tables. `check`: also as a run would read them. */
export const getTables = async (check = false, sessionId = DEFAULT_SESSION_ID) =>
  answer<ProcurementTables>(await fetch(`${API_BASE}/api/procurement/tables?session_id=${encodeURIComponent(sessionId)}&check=${check}`));

/** Cases side by side. `values` and `change` (from the first case) have one entry for each; null = the case does not have it. */
export interface Comparison {
  cases: { run: string; label: string }[];
  currency: string;
  rows: { part: string; site: string; year: number | null; item: string; unit: string; values: (number | null)[]; change: (number | null)[] }[];
  notes: string[];
}
export const compareCases = async (runs: string[]) => answer<Comparison>(await fetch(`${API_BASE}/api/procurement/compare?runs=${runs.map(encodeURIComponent).join(',')}`));

/** The price loop: grid and site in turns. */
export interface LoopSite {
  site: string; bus: string; meanPrice: number | null; loadMwh: number; drawMwh: number | null; outsideMwh: number | null; answerMwh: number | null;
  priceChange: number | null; drawChange: number | null; change: number | null; cost: number | null;
}
export interface LoopPass { pass: number; gridRun: string | null; siteRun: string | null; start: boolean; error: string | null; cost: number | null; change: number | null; sites: LoopSite[] }
export interface LoopEnd {
  siteRun: string; cost: number | null; firstCost: number | null; costChange: number | null;
  sites: { site: string; bus: string; meanPrice: number; firstMeanPrice: number; meanPriceChange: number; drawMwh: number; firstDrawMwh: number; cost: number; firstCost: number }[];
  plan: { site: string; total: number; offers: { offer: string; mw: number | null; energyMwh: number | null }[]; equipment: { name: string; size: number | null; unit: string | null }[] }[];
}
export interface PriceLoop {
  state: 'none' | 'ready' | 'running' | 'next' | 'settled' | 'not settled' | 'error' | 'changed';
  message: string;
  inputs: { tolerance: number | null; maxIterations: number | null; damping: number | null };
  targets: string[];
  passes: LoopPass[];
  end: LoopEnd | null;
  notes: string[];
}
export const getLoop = async () => answer<PriceLoop>(await fetch(`${API_BASE}/api/procurement/loop?session_id=${encodeURIComponent(DEFAULT_SESSION_ID)}`));
export const setLoop = (rule: { tolerance: number | string | null; maxIterations: number | string | null; damping: number | string | null }) => post<PriceLoop>('loop', DEFAULT_SESSION_ID, rule);

// The pages name the session of their place (`usePlace`): that of the project, or of a case.
export const makeSite = (site: NewSite, sessionId: string) => post<{ site: string; problems: string[] }>('site', sessionId, site);
export const addHeat = (heat: NewHeat, sessionId: string) => post<{ problems: string[] }>('heat', sessionId, heat);
/** Replace a table. A wrong value is refused; a missing one is stored and named in `problems`. */
export const saveRows = (table: TableId, rows: Cells[], sessionId: string) => post<{ rows: Cells[]; problems: string[] }>('rows', sessionId, { table, rows, replace: true });
export const saveSeries = (name: string, values: number[], sessionId: string) => post<{ series: SeriesSummary[] }>('series', sessionId, { name, values });
export const removeSeries = (name: string, sessionId: string) => post<{ series: SeriesSummary[] }>('series', sessionId, { name, remove: true });
