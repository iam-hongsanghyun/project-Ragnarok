/** The offers of a day as a game: `/api/market/games` (backend/structure/stages/market_game/routes.py). */
import { PLACE_SESSION } from 'app/place/session';
import { API_BASE } from 'app/constants';
import { SESSION_HEADER } from 'app/session/api/session';
import type { MarketSettings, RunStatus } from 'app/market_cards/api';

/** The project setting of the search. Same key as `market_game/settings.py`; a blank one is left to Mago. */
export const GAME_SETTINGS_KEY = 'ragnarok:market:game';

export interface GameSettings {
  ask?: 'all' | 'round' | 'least';
  turn?: 'in turn' | 'at once';
  order?: string;
  gain?: number;
  mostRounds?: number;
  ties?: 'first' | 'last' | 'random';
  starts?: { start: string; player: string; move: number }[];
  randomStarts?: number;
  seed?: number;
  roundTo?: number;
}
const KEYS: (keyof GameSettings)[] = ['ask', 'turn', 'order', 'gain', 'mostRounds', 'ties', 'starts', 'randomStarts', 'seed', 'roundTo'];

/** How many dispatches a search may take: `most` counts the day at cost too. */
export interface GameCount {
  companies: Record<string, number[]>;
  ask: string;
  combinations: number;
  per_round: number;
  rounds: number;
  starts: number;
  most: number;
}

/** One set of markups: what each company earns, and the day it makes. `error`: why the market does not take these offers. */
export interface Profile {
  companies: { company: string; markup: number; payoff: number | null }[];
  price?: Record<string, number>;
  /** Missing or null when a unit that runs has no cost. */
  cost?: number | null;
  lost_mwh?: number;
  error?: string;
}
export interface GameStart { start: string; result: string; rounds: number; gain_left: number | null; at: Profile | null; cycle: Profile[] }
export interface GameResult {
  equilibria: Profile[];
  complete: boolean;
  starts: GameStart[];
  at_cost: Profile | null;
  holds: string;
}
export interface Game {
  game: string;
  created: string;
  day: string;
  /** The stored run the day comes from; '' = the opening state of the project. */
  run: string;
  status: RunStatus;
  error: string | null;
  count: GameCount;
  done: number;
  seconds: number;
  result: GameResult | null;
}

export interface GameSource { run: string; day: string }

async function call<T>(path: string, method = 'GET', body?: unknown): Promise<T> {
  const init = body === undefined ? { method, headers: SESSION_HEADER } : { method, headers: { 'Content-Type': 'application/json', ...SESSION_HEADER }, body: JSON.stringify(body) };
  const resp = await fetch(`${API_BASE}/api/market/games${path}`, init);
  if (!resp.ok) {
    let detail: unknown = resp.statusText;
    try { detail = (await resp.json())?.detail ?? detail; } catch { /* no JSON body */ }
    throw new Error(typeof detail === 'string' ? detail : JSON.stringify(detail));
  }
  return resp.json() as Promise<T>;
}

/** What the screen shows, whole: a blank setting is sent as null, so that it does not fall back to a stored one. */
const asked = (from: GameSource, settings: GameSettings, runSettings: MarketSettings) => ({
  sessionId: PLACE_SESSION, ...from, settings: Object.fromEntries(KEYS.map((k) => [k, settings[k] ?? null])), runSettings,
});
const one = (game: string) => `/${encodeURIComponent(game)}`;

export const countGame = (from: GameSource, settings: GameSettings, runSettings: MarketSettings) =>
  call<{ count: GameCount }>('/check', 'POST', asked(from, settings, runSettings)).then((r) => r.count);
export const startGame = (from: GameSource, settings: GameSettings, runSettings: MarketSettings) => call<Game>('', 'POST', asked(from, settings, runSettings));
export const listGames = () => call<{ games: Game[] }>('').then((r) => r.games);
export const stopGame = (game: string) => call<Game>(`${one(game)}/stop`, 'POST');
export const continueGame = (game: string) => call<Game>(`${one(game)}/continue`, 'POST');
export const deleteGame = (game: string) => call<{ deleted: string }>(one(game), 'DELETE');
