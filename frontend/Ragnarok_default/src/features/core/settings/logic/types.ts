/**
 * Settings type definitions — split from `features/core/settings/useSettings.ts`
 * so lib code (helpers, exporters, etc.) can reference the shape without
 * pulling in the React hook.
 *
 * The actual hook (`useSettings`) lives in `features/core/settings/useSettings.ts`
 * and re-exports these for back-compatibility.
 */

import type { AdvancedSolveOptions } from './advancedSolve';
import type { Limits } from './limits';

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
  loadSheddingCost: number; // VOLL in the currently-selected currency, per MWh
  discountRate: number; // Project discount rate; written into the workbook's discount_rate column by Forge -> Fill discount rate (PyPSA annuitises overnight_cost with the row's own rate)
  queuePollSeconds: number; // How often the Queue tab polls while a run is active
  /** Comma-separated TabModuleIds shown in the app (Settings →
   *  Modules). A plain string — not an array — so the value survives the
   *  key/value RAGNAROK_Settings sheet of a project export. Parse with
   *  `parseEnabledModules` (src/shell/tabs/registry). Core tabs are unaffected. */
  enabledModules: string;
  /** Comma-separated TabModuleIds the user has already been offered. A registered module missing from it is switched on once
   *  (`reconcileEnabledModules`), so a module added later is not hidden by a list saved earlier; one the user turned off stays off. */
  seenModules?: string;
}
