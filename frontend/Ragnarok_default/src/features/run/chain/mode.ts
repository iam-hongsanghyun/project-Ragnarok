/** What the Chain tab shows: the optimisation chain or the market simulation. A project setting; same key as `market_clock/settings.py`. */
export const MODE_KEY = 'ragnarok:market:mode';
export type ChainMode = 'optimisation' | 'simulation';

/** Choose before the tab is there to be switched. */
export function storeMode(mode: ChainMode): void {
  try { window.localStorage.setItem(MODE_KEY, JSON.stringify(mode)); } catch { /* quota or privacy mode */ }
}
