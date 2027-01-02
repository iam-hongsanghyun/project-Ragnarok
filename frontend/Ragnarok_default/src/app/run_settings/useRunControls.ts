import { useCallback, useMemo, useState } from 'react';
import type { AppSettings } from 'app/project_settings/logic/types';
import { defaultPathwayConfig, getDefaultSelectedPeriod } from 'app/run_settings/logic/pathway';
import { strideNotice } from 'app/workbook/resolution';
import { defaultRollingConfig, normalizeRollingConfig } from 'app/run_settings/logic/rolling';
import { defaultSamplingConfig, normalizeSamplingConfig } from 'app/run_settings/logic/sampling';
import { DEFAULT_CONSTRAINTS, RUN_WINDOW } from 'app/constants';
import {
  CarbonPriceScheduleEntry,
  CustomConstraint,
  PathwayConfig,
  RollingHorizonConfig,
  SamplingConfig,
  ScenarioPreset,
} from 'app/types';
import { useToast } from 'app/components/Toast';
import { usePersistedState } from 'app/hooks/usePersistedState';
import { blockChanges, runBlocks, takeBlocks, type RunBlockConfigs, type RunBlockKey } from './logic/blocks';
import type { ModelSettings } from './logic/modelSettings';
import { buildScenarioPreset } from './logic/scenarios';
import { DEFAULT_ITERATIVE_EXPANSION } from 'app/run_settings/logic/advancedSolve';
import { advancedWithBlocks, blocksToKeep, withBlocks, type RunStart } from 'app/run_settings/logic/runChoice';

/** The live settings of the next run: read as a scenario, and set from one. */
export function useRunControls({ settings, updateSettings }: { settings: AppSettings; updateSettings: (patch: Partial<AppSettings>) => void }) {
  const { showToast } = useToast();

  const [maxSnapshots, setMaxSnapshots] = useState<number>(RUN_WINDOW.initialMaxSnapshots);
  const [snapshotStart, setSnapshotStart] = useState(RUN_WINDOW.initialSnapshotStart);
  const [snapshotEnd, setSnapshotEnd] = useState(RUN_WINDOW.defaultSnapshotEnd);
  const [snapshotWeight, setSnapshotWeight] = useState(RUN_WINDOW.defaultSnapshotWeight);
  const [constraints, setConstraints] = useState<CustomConstraint[]>(DEFAULT_CONSTRAINTS);
  const [carbonPrice, setCarbonPrice] = useState<number | null>(0);
  const [forceLp, setForceLp] = useState<boolean>(false);

  const [dryRun, setDryRun] = usePersistedState<boolean>('ui:app:dry-run', false);

  const [pathwayConfig, setPathwayConfig] = useState<PathwayConfig>(() => defaultPathwayConfig());
  const [rollingConfig, setRollingConfig] = useState<RollingHorizonConfig>(() => defaultRollingConfig());
  const [samplingConfig, setSamplingConfig] = useState<SamplingConfig>(() => defaultSamplingConfig());
  const [modelSettings, setModelSettings] = useState<ModelSettings>({ customDsl: '', carbonLibrary: [] });
  const [modes, setModes] = useState<RunBlockConfigs>(() => takeBlocks({}));
  const [ownerColumn, setOwnerColumn] = useState<string>('owner');
  const [carbonPriceSchedule, setCarbonPriceSchedule] = useState<CarbonPriceScheduleEntry[]>([]);

  /** Change the settings of one block: a run mode, an analysis, a market. */
  const setMode = useCallback((key: RunBlockKey, config: object) => setModes((now) => ({ ...now, [key]: config })), []);
  const modeChanges = useMemo(() => blockChanges(setMode), [setMode]);
  const setCustomDsl = useCallback((customDsl: string) => setModelSettings((now) => ({ ...now, customDsl })), []);
  const setCarbonLibrary = useCallback((carbonLibrary: ModelSettings['carbonLibrary']) => setModelSettings((now) => ({ ...now, carbonLibrary })), []);

  const captureCurrentScenario = useCallback((overrides: Partial<ScenarioPreset> = {}): ScenarioPreset => (
    buildScenarioPreset({
      id: overrides.id,
      label: overrides.label,
      notes: overrides.notes,
      snapshotStart,
      snapshotEnd,
      snapshotWeight,
      carbonPrice,
      carbonPriceSchedule,
      discountRate: settings.discountRate,
      forceLp,
      enableLoadShedding: settings.enableLoadShedding,
      loadSheddingCost: settings.loadSheddingCost,
      pathwayConfig: {
        ...pathwayConfig,
        selectedPeriod: getDefaultSelectedPeriod(pathwayConfig),
      },
      rollingConfig: normalizeRollingConfig(rollingConfig),
      samplingConfig: normalizeSamplingConfig(samplingConfig),
      ...modes,
      ownerColumn,
      constraints,
      // modelOverrides are per-scenario data, not a live control — carry them
      // through from the caller (preserve on Update; [] for a fresh capture).
      modelOverrides: overrides.modelOverrides,
    })
  ), [
    snapshotStart,
    snapshotEnd,
    snapshotWeight,
    carbonPrice,
    carbonPriceSchedule,
    settings.discountRate,
    settings.enableLoadShedding,
    settings.loadSheddingCost,
    forceLp,
    pathwayConfig,
    rollingConfig,
    samplingConfig,
    modes,
    ownerColumn,
    constraints,
  ]);

  /** The settings of the next run with the choice of the run box over them. Nothing is stored. */
  const captureChoice = useCallback((start: RunStart, overrides: Partial<ScenarioPreset> = {}): { preset: ScenarioPreset; advancedSolve: AppSettings['advancedSolve'] } => ({
    preset: { ...withBlocks(captureCurrentScenario(overrides), start.blocks), forceLp: start.forceLp },
    advancedSolve: advancedWithBlocks(settings.advancedSolve ?? {}, start.blocks, () => ({ ...DEFAULT_ITERATIVE_EXPANSION })),
  }), [captureCurrentScenario, settings.advancedSolve]);

  /** Store what the choice switched off in the settings of the pages. What it switched on is only in the run that was started (`blocksToKeep`). */
  const applyChoice = useCallback((start: RunStart) => {
    const blocks = blocksToKeep(start.blocks);
    const { preset, advancedSolve } = captureChoice({ ...start, blocks });
    const write: Record<string, () => void> = {
      pathwayConfig: () => setPathwayConfig(preset.pathwayConfig),
      rollingConfig: () => setRollingConfig(preset.rollingConfig),
      samplingConfig: () => setSamplingConfig(preset.samplingConfig),
      twoStage: () => updateSettings({ advancedSolve }),
      iterativeExpansion: () => updateSettings({ advancedSolve }),
    };
    Object.keys(blocks).forEach((key) => write[key]?.());
    const changed = runBlocks().filter(({ key }) => key in blocks).map(({ key }) => [key, preset[key]]);
    setModes((now) => ({ ...now, ...Object.fromEntries(changed) }));
    setForceLp(start.forceLp);
    setDryRun(start.dryRun);
  }, [captureChoice, setDryRun, updateSettings]);

  // Apply EVERY run-mode config a scenario carries - run window, weights, carbon,
  // constraints, discount rate, pathway / rolling / sampling and all the mode
  // configs (stochastic, SCLOPF, reserve, ramp, MGA, ESS, ...). The one place a
  // scenario becomes live state: used when the user picks a scenario AND when a
  // model is loaded (so a loaded model's active scenario takes effect, instead of
  // the previous model's settings leaking into it). Presets saved before a mode
  // existed normalise to disabled. The window is held inside
  // `modelSnapshots`; a scenario without an end runs to the last of them.
  const applyScenarioConfigs = useCallback((scenario: ScenarioPreset, modelSnapshots: number) => {
    const nextEnd = Math.max(1, Math.min(modelSnapshots, scenario.snapshotEnd ?? modelSnapshots));
    const nextStart = Math.max(0, Math.min(scenario.snapshotStart, nextEnd - 1));
    setSnapshotStart(nextStart);
    setSnapshotEnd(nextEnd);
    // A run-time stride no longer exists (core cleanup step 4): the resolution is the workbook's. Say so instead of ignoring it.
    setSnapshotWeight(1);
    const strideMessage = strideNotice(scenario.snapshotWeight);
    if (strideMessage) showToast(strideMessage, 'info');
    setCarbonPrice(scenario.carbonPrice);
    setForceLp(scenario.forceLp);
    setCarbonPriceSchedule((scenario.carbonPriceSchedule ?? []).map((row) => ({ ...row })));
    setConstraints(scenario.constraints.map((row) => ({ ...row })));
    updateSettings({
      discountRate: scenario.discountRate,
      // A scenario that does not state them leaves the settings of the project.
      ...(scenario.enableLoadShedding != null ? { enableLoadShedding: scenario.enableLoadShedding } : {}),
      ...(scenario.loadSheddingCost != null ? { loadSheddingCost: scenario.loadSheddingCost } : {}),
    });
    setPathwayConfig({
      ...scenario.pathwayConfig,
      selectedPeriod: getDefaultSelectedPeriod(scenario.pathwayConfig),
    });
    setRollingConfig(normalizeRollingConfig(scenario.rollingConfig));
    // Presets saved before these modes were captured normalize to disabled —
    // applying a preset restores the FULL run configuration either way.
    setSamplingConfig(normalizeSamplingConfig(scenario.samplingConfig ?? defaultSamplingConfig()));
    setModes(takeBlocks(scenario));
    setOwnerColumn(scenario.ownerColumn ?? 'owner');
  }, [updateSettings, showToast]);

  return {
    maxSnapshots, setMaxSnapshots, snapshotStart, setSnapshotStart, snapshotEnd, setSnapshotEnd, snapshotWeight, setSnapshotWeight, constraints,
    setConstraints, carbonPrice, setCarbonPrice, forceLp, setForceLp, dryRun, setDryRun, pathwayConfig, setPathwayConfig, rollingConfig,
    setRollingConfig, samplingConfig, setSamplingConfig, modes, setMode, modeChanges, ownerColumn, setOwnerColumn, carbonPriceSchedule, setCarbonPriceSchedule,
    modelSettings, setModelSettings, customDsl: modelSettings.customDsl, setCustomDsl, carbonLibrary: modelSettings.carbonLibrary, setCarbonLibrary,
    captureCurrentScenario, captureChoice, applyChoice, applyScenarioConfigs,
  };
}

export type RunControls = ReturnType<typeof useRunControls>;
