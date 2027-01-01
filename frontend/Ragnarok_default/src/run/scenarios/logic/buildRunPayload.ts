/**
 * Pure builder for a run's `{scenario, options}` body from a ScenarioPreset.
 *
 * This is the de-Reactified form of the block that used to live inline in
 * `handleRunModel` (`run/queue/useRunSubmit.ts`) — it read ~25 pieces of live React state. Sourcing
 * every scenario field off a `preset` argument instead lets a BATCH build one
 * payload per scenario (each with its own settings + model overrides) without
 * touching the user's live controls. For the single-run path the caller passes
 * `captureCurrentScenario()` (a preset snapshot of the live controls), so the
 * result is byte-identical to the old inline code.
 *
 * `uiOpts` carries the fields that are NOT part of a preset (backend id, run
 * filename, date format, solver knobs) plus the `scenarioLabel` the caller wants
 * the stored run tagged with. `constraintSpecs` come from the model-level custom
 * DSL (shared across all scenarios), not the preset.
 */
import type { ConstraintSpec, ScenarioPreset } from 'app/types';
import type { DateFormat, SolverType } from 'app/project_settings/logic/types';
import type { AppSettings } from 'app/project_settings/logic/types';
import { getDefaultSelectedPeriod } from 'structure/horizon/logic/pathway';
import { normalizeRollingConfig } from 'structure/horizon/logic/rolling';
import { normalizeSamplingConfig } from 'structure/horizon/logic/sampling';
import { advancedSolveToOptions } from 'run/queue/options/logic/advancedSolve';
import type { AdvancedSolveOptions } from 'app/project_settings/logic/advancedSolve';

export interface RunUiOptions {
  /** The engine the project names: 'pypsa', or one that is gone in an old project (the run is then refused). */
  backend?: string;
  /** Label the stored run is tagged with (drives the Comparison pivot). For a
   *  single run: the active scenario's label; for a batch: each preset's label. */
  scenarioLabel: string | null;
  filename: string;
  dateFormat: DateFormat;
  solverThreads: number;
  solverType: SolverType;
  solveAcceptance: AppSettings['solveAcceptance'];
  objectiveAutoScale: boolean;
  /** Advanced n.optimize options from Run → Queue → Solver (optional). */
  advancedSolve?: AdvancedSolveOptions;
  /** The project's load shedding, for a scenario that does not state its own. */
  enableLoadShedding?: boolean;
  loadSheddingCost?: number | null;
}

export interface RunPayloadBody {
  scenario: {
    constraints: ScenarioPreset['constraints'];
    constraintSpecs: ConstraintSpec[];
    carbonPrice: number | null;
    discountRate: number | null;
  };
  options: Record<string, unknown>;
}

export function buildRunPayload(
  preset: ScenarioPreset,
  uiOpts: RunUiOptions,
  constraintSpecs: ConstraintSpec[],
): RunPayloadBody {
  const scenario = {
    constraints: preset.constraints.filter((c) => c.enabled),
    constraintSpecs,
    carbonPrice: preset.carbonPrice,
    discountRate: preset.discountRate,
  };

  const options: Record<string, unknown> = {
    backend: uiOpts.backend ?? 'pypsa',
    // No end stated: the run goes to the last snapshot of its model.
    snapshotCount: preset.snapshotEnd === null ? null : preset.snapshotEnd - preset.snapshotStart,
    snapshotStart: preset.snapshotStart,
    snapshotEnd: preset.snapshotEnd,
    snapshotWeight: preset.snapshotWeight,
    forceLp: preset.forceLp,
    scenarioLabel: uiOpts.scenarioLabel,
    filename: uiOpts.filename,
    dateFormat: uiOpts.dateFormat,
    solverThreads: uiOpts.solverThreads,
    solverType: uiOpts.solverType,
    solveAcceptance: uiOpts.solveAcceptance,
    objectiveAutoScale: uiOpts.objectiveAutoScale,
    ...advancedSolveToOptions(uiOpts.advancedSolve),
    enableLoadShedding: preset.enableLoadShedding ?? uiOpts.enableLoadShedding,
    loadSheddingCost: preset.loadSheddingCost ?? uiOpts.loadSheddingCost,
    pathwayConfig: {
      ...preset.pathwayConfig,
      selectedPeriod: getDefaultSelectedPeriod(preset.pathwayConfig),
    },
    rollingConfig: normalizeRollingConfig(preset.rollingConfig),
    samplingConfig: normalizeSamplingConfig(preset.samplingConfig),
    stochasticConfig: preset.stochasticConfig,
    securityConstrainedConfig: preset.securityConstrainedConfig,
    reserveConfig: preset.reserveConfig,
    dayAheadConfig: preset.dayAheadConfig,
    retirementConfig: preset.retirementConfig,
    capacityMarketConfig: preset.capacityMarketConfig,
    procurementConfig: preset.procurementConfig,
    outageMcConfig: preset.outageMcConfig,
    correlatedSamplingConfig: preset.correlatedSamplingConfig,
    rampConfig: preset.rampConfig,
    elccConfig: preset.elccConfig,
    convergenceConfig: preset.convergenceConfig,
    lmpDecompositionConfig: preset.lmpDecompositionConfig,
    powerFlowConfig: preset.powerFlowConfig,
    marketSimConfig: preset.marketSimConfig,
    contingencyConfig: preset.contingencyConfig,
    mgaConfig: preset.mgaConfig,
    merchantConfig: preset.merchantConfig,
    bidStrategyConfig: preset.bidStrategyConfig,
    assetSwapConfig: preset.assetSwapConfig,
    essConfig: preset.essConfig,
    ppaConfig: preset.ppaConfig,
    demandResponseConfig: preset.demandResponseConfig,
    ownerColumn: preset.ownerColumn,
    financeConfig: preset.financeConfig,
    carbonPriceSchedule: preset.carbonPriceSchedule,
  };

  // Per-scenario model overrides (capacity, etc.) — applied server-side to the
  // run's model snapshot. Only sent when present so a plain run's body is
  // unchanged from before this feature existed.
  if (preset.modelOverrides && preset.modelOverrides.length > 0) {
    options.modelOverrides = preset.modelOverrides;
  }

  return { scenario, options };
}
