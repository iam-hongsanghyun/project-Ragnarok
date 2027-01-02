/** Calls of the market simulation: stored settings, input check, and starting, stopping and deleting a run (backend/structure/stages/market_clock/routes.py). */
import { PLACE_SESSION } from 'app/place/session';
import { API_BASE } from 'app/constants';
import { SESSION_HEADER } from 'app/session/api/session';
import {
  answer, getMarket, runPath, STAGES, type MarketRun, type MarketRunDetail, type MarketSettings, type Stage,
} from 'app/market_cards/api';
import type { ChainSetting } from 'structure/stages/chain/api';

const KEYS: (keyof MarketSettings)[] = ['stages', 'order', 'ltPlan', 'timing', 'years', 'fromYear', 'toYear', 'days', 'periods', 'seriesYear', 'policy', 'policies', 'seed', 'actors'];

export type Connected = Record<string, boolean>;

export interface InputCheck {
  ok: boolean;
  problems: string[];
  notes: string[];
  tables: Record<string, number>;
  /** Steps of the plan by stage, and how long one round of the loop is. */
  steps: (Record<Stage, number> & { period: { every: number; unit: string } }) | null;
  /** How many runs a start makes: one for each policy set. */
  runs?: number;
  connected: Connected;
}

const post = <T>(path: string, body: Record<string, unknown> = {}): Promise<T> =>
  fetch(`${API_BASE}/api/market${path}`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }).then((r) => answer<T>(r));

/** What the screen shows, whole: a blank setting is sent as null, so that it does not fall back to a stored one. */
const whole = (settings: MarketSettings) => ({
  ...Object.fromEntries(KEYS.map((k) => [k, settings[k] ?? null])),
  timing: settings.timing ? Object.fromEntries(STAGES.map((s) => [s, { every: null, ahead: null, hours: null, ...settings.timing?.[s] }])) : null,
});

/** By stage, the settings of the chain it reads when it is optimised. */
export type ChainSettingsUsed = Partial<Record<Stage, ChainSetting[]>>;
export const getStored = () => getMarket<{ connected: Connected; chainSettings?: ChainSettingsUsed }>('/settings', { session_id: PLACE_SESSION });
export const checkInputs = (settings: MarketSettings) => post<InputCheck>('/check', { sessionId: PLACE_SESSION, settings: whole(settings) });
export const startRun = (title: string, settings: MarketSettings) => post<MarketRun>('/runs', { sessionId: PLACE_SESSION, title, settings: whole(settings) });
/** Start with the settings that the project has stored, as the run box does. */
export const startStoredRun = () => post<MarketRun>('/runs', { sessionId: PLACE_SESSION, title: '', settings: {} });
export const listRuns = () => getMarket<{ runs: MarketRun[] }>('/runs').then((r) => r.runs);
export const getRun = (run: string) => getMarket<MarketRunDetail>(runPath(run));
export const stopRun = (run: string) => post<MarketRun>(`${runPath(run)}/stop`);
export const continueRun = (run: string) => post<MarketRun>(`${runPath(run)}/continue`);
export const deleteRun = (run: string) => fetch(`${API_BASE}/api/market${runPath(run)}`, { method: 'DELETE', headers: SESSION_HEADER }).then((r) => answer<{ deleted: string }>(r));
