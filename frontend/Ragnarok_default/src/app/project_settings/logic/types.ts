/**
 * Settings type definitions — split from `settings/useSettings.ts`
 * so lib code (helpers, exporters, etc.) can reference the shape without
 * pulling in the React hook.
 *
 * The actual hook (`useSettings`) lives in `settings/useSettings.ts`
 * and re-exports these for back-compatibility.
 */

import type { AdvancedSolveOptions } from './advancedSolve';
import type { Limits } from './limits';
import type { NetworkConfig, SitingScreeningConfig } from './moduleConfigs';
import type { Thresholds } from './thresholds';

export type DateFormat = 'auto' | 'dmy' | 'mdy' | 'ymd';
// HiGHS method (HiGHS is the default solver; advancedSolve.solverName picks another).
// 'auto' lets HiGHS choose.
// 'hipo' uses HiGHS's HiPO interior-point solver where the build includes it,
// and falls back to IPM elsewhere (handled server-side) — so it's safe to pick
// on any machine.
export type SolverType = 'auto' | 'simplex' | 'ipm' | 'pdlp' | 'hipo';
// Run-result gate. 'lenient' (default) accepts any solve the toolchain
// validated (linopy status ok) even when HiGHS reports condition='unknown'
// (typical for interior-point runs without crossover). 'strict' requires
// condition='optimal' — vertex-optimal solutions with exact shadow prices.
export type SolveAcceptance = 'lenient' | 'strict';

export interface AppSettings {
  /** The engine: 'pypsa'. An old project can still name one that is gone; it is kept until the user changes it. */
  backend: string;
  /** Advanced n.optimize options (solver, losses, piecewise ...); see advancedSolve.ts. */
  advancedSolve?: AdvancedSolveOptions;
  /** Settings → Limits; an absent key = no limit. */
  limits?: Limits;
  /** Settings → Calculation; an absent field = its default (moduleConfigs.ts). */
  networkConfig?: Partial<NetworkConfig>;
  sitingScreeningConfig?: Partial<SitingScreeningConfig>;
  /** Settings → Thresholds; an absent key = its start value. */
  thresholds?: Thresholds;
  dateFormat: DateFormat;
  solverThreads: number; // 0 = let HiGHS decide (all cores)
  solverType: SolverType;
  solveAcceptance: SolveAcceptance;
  // Pass HiGHS user_objective_scale=-1 — auto-scales a wide-ranging objective
  // (results-neutral) so simplex/PDLP converge faster on badly-scaled LPs.
  objectiveAutoScale: boolean;
  currencyCode: string; // ISO 4217 code, e.g. "USD"
  currencySymbol: string; // display symbol, e.g. "$"
  enableLoadShedding: boolean;
  // The next three: null = emptied, so the default of SETTINGS_DEFAULTS applies.
  loadSheddingCost: number | null; // VOLL in the currently-selected currency, per MWh
  discountRate: number | null; // Project discount rate; written into the workbook's discount_rate column by Forge -> Fill discount rate (PyPSA annuitises overnight_cost with the row's own rate)
  queuePollSeconds: number | null; // How often Run → Queue polls while a run is active
  /** Allow the unconfirmed experimental functions, on the screen and over MCP (default false: hidden and refused). */
  showExperimental: boolean;
}
