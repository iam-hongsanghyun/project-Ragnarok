/** What the cards of the actor market share of its server: the settings of a run, the runs, and reading one (backend/structure/stages/market_clock/routes.py). */
import { API_BASE } from 'app/constants';

/** The project setting of a market run. Same key as `market_clock/settings.py`. */
export const MARKET_SETTINGS_KEY = 'ragnarok:market:settings';

/** The stages, in the order they run in a year. */
export const STAGES = ['LT', 'PASA', 'MT', 'ST'] as const;
export type Stage = typeof STAGES[number];
/** How a stage is done. `optimise`: solved for the least cost of the whole system, and no company decides in it. */
export const WAYS = ['off', 'optimise', 'simulate'] as const;
export type Way = typeof WAYS[number];
export type StageWays = Partial<Record<Stage, Way>>;
export const wayOf = (stages: StageWays | undefined, stage: Stage): Way => stages?.[stage] ?? 'simulate';

/** When a stage decides: how often, how far it looks beyond that (years for LT, months for PASA and MT, days for ST), and its time step in hours. */
export interface Timing { every?: number; ahead?: number; hours?: number }

/** With LT less often than every year: a year the later stages run, counted from 1 = the year LT decides in, and how many years it stands for. */
export interface RunYear { year?: number; standsFor?: number }

/** One stretch of days; each day in it stands for `weight` days. A blank value is missing, not zero. */
export interface Period { from?: string; to?: string; weight?: number }

export interface MarketSettings {
  /** How each stage is done. One that is not stated is simulated. */
  stages?: StageWays;
  /** `loop`: LT, PASA, MT, ST, then the next LT, which sees their results. `once`: LT of all years first. Not stated = `loop`. */
  order?: 'loop' | 'once';
  /** Of an optimised LT. `yearly`: solved at every LT with what is known then; `whole`: all years together in the first. Not stated: `whole` with `once`, else `yearly`. */
  ltPlan?: 'yearly' | 'whole';
  timing?: Partial<Record<Stage, Timing>>;
  /** Not stated = every year is run. */
  years?: RunYear[];
  fromYear?: number;
  toYear?: number;
  days?: 'all' | 'periods';
  periods?: Period[];
  seriesYear?: number;
  /** The policy set of the run; not stated = none. */
  policy?: string;
  /** Two or more sets to compare in the place of `policy`, each in a run of its own; '' = no policy. */
  policies?: string[];
  seed?: number;
  actors?: string;
}

/** The policy sets a run is started with; '' = no policy. Always at least one. */
export const setsOf = (settings: MarketSettings): string[] => (settings.policies?.length ? settings.policies : [settings.policy ?? '']);
export function withSets(settings: MarketSettings, sets: readonly string[]): MarketSettings {
  const { policy: _one, policies: _more, ...rest } = settings;
  return sets.length > 1 ? { ...rest, policies: [...sets] } : sets[0] ? { ...rest, policy: sets[0] } : rest;
}

export type RunStatus = 'new' | 'queued' | 'starting' | 'running' | 'stopping' | 'stopped' | 'interrupted' | 'failed' | 'done';

export interface MarketRun {
  run: string;
  title: string;
  created: string;
  status: RunStatus;
  error: string | null;
  settings: MarketSettings;
  /** The stages it runs. */
  stages: Stage[];
  /** Steps of the whole plan, and those that are done. */
  steps: number;
  done: number;
  seconds: number;
  last: { stage: string; start: string; year: number } | null;
  /** The runs that were started together, one for each policy set, in their order. */
  together?: string[] | null;
}

export interface RunStep {
  position: number;
  step: number;
  stage: string;
  year: number;
  start: string;
  end: string;
  weight: number;
  seconds: number;
  notes: string[];
  /** Days only: mean price by place ('' = the whole system) and use. */
  info: { price?: Record<string, number>; use_mwh?: number };
}

export interface MarketRunDetail extends MarketRun {
  log: RunStep[];
  /** Result tables of a run and their columns. */
  tables: Record<string, string[]>;
}

export type Cell = string | number | null;
export interface TablePage { table: string; columns: string[]; total: number; offset: number; limit: number; rows: Record<string, Cell>[] }

/** Whether the run may still change by itself. */
export const isActive = (status: RunStatus): boolean => status === 'new' || status === 'queued' || status === 'starting' || status === 'running' || status === 'stopping';

export async function answer<T>(resp: Response): Promise<T> {
  if (!resp.ok) {
    let detail: unknown = resp.statusText;
    try { detail = (await resp.json())?.detail ?? detail; } catch { /* non-JSON */ }
    throw new Error(typeof detail === 'string' ? detail : JSON.stringify(detail));
  }
  return resp.json() as Promise<T>;
}

export function getMarket<T>(path: string, params: Record<string, string | number | undefined> = {}): Promise<T> {
  const query = new URLSearchParams(Object.entries(params).filter(([, v]) => v !== undefined).map(([k, v]) => [k, String(v)])).toString();
  return fetch(`${API_BASE}/api/market${path}${query ? `?${query}` : ''}`).then((r) => answer<T>(r));
}

export const runPath = (run: string) => `/runs/${encodeURIComponent(run)}`;
/** A page of a result table; `where` holds column values. Without `limit` the server's page size applies. */
export const getTable = (run: string, table: string, offset: number, where: Record<string, string>) =>
  getMarket<TablePage>(`${runPath(run)}/table`, { ...where, table, offset });
