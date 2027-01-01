import { useCallback, useState } from 'react';
import type { AppSettings } from 'app/project_settings/logic/types';
import { defaultPathwayConfig, getDefaultSelectedPeriod } from 'structure/horizon/logic/pathway';
import { strideNotice } from 'model/time/logic/resolution';
import { defaultRollingConfig, normalizeRollingConfig } from 'structure/horizon/logic/rolling';
import { defaultSamplingConfig, normalizeSamplingConfig } from 'structure/horizon/logic/sampling';
import { DEFAULT_CONSTRAINTS, RUN_WINDOW } from 'app/constants';
import {
  AssetSwapConfig,
  BidStrategyConfig,
  CarbonPriceScheduleEntry,
  CarbonScheduleProfile,
  ContingencyConfig,
  ConvergenceConfig,
  CorrelatedSamplingConfig,
  CustomConstraint,
  DemandResponseConfig,
  ElccConfig,
  EssConfig,
  FinanceConfig,
  LmpDecompositionConfig,
  MarketSimConfig,
  MerchantConfig,
  MgaConfig,
  OutageMcConfig,
  CapacityMarketConfig,
  ProcurementConfig,
  DayAheadConfig,
  RetirementConfig,
  PathwayConfig,
  PowerFlowConfig,
  PpaConfig,
  RampConfig,
  ReserveConfig,
  RollingHorizonConfig,
  SamplingConfig,
  ScenarioPreset,
  SecurityConstrainedConfig,
  StochasticConfig,
} from 'app/types';
import { useToast } from 'app/components/Toast';
import { usePersistedState } from 'app/hooks/usePersistedState';
import {
  buildScenarioPreset, defaultAssetSwapConfig, defaultBidStrategyConfig, defaultContingencyConfig, defaultConvergenceConfig,
  defaultCorrelatedSamplingConfig, defaultDemandResponseConfig, defaultElccConfig, defaultEssConfig, defaultFinanceConfig,
  defaultLmpDecompositionConfig, defaultMerchantConfig, defaultMgaConfig, defaultOutageMcConfig, defaultPowerFlowConfig, defaultPpaConfig,
  defaultRampConfig, defaultCapacityMarketConfig, defaultProcurementConfig, defaultDayAheadConfig, defaultReserveConfig, defaultSclopfConfig, defaultStochasticConfig,
  defaultMarketSimConfig,
} from './logic/scenarios';
import { defaultRetirementConfig } from 'app/retirement/logic/config';
import { DEFAULT_ITERATIVE_EXPANSION } from 'run/queue/options/logic/advancedSolve';
import { advancedWithBlocks, blocksToKeep, withBlocks, type RunStart } from 'run/queue/logic/runChoice';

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
  const [customDsl, setCustomDsl] = useState<string>('');
  const [stochasticConfig, setStochasticConfig] = useState<StochasticConfig>(defaultStochasticConfig);
  const [sclopfConfig, setSclopfConfig] = useState<SecurityConstrainedConfig>(defaultSclopfConfig);
  const [reserveConfig, setReserveConfig] = useState<ReserveConfig>(defaultReserveConfig);
  const [dayAheadConfig, setDayAheadConfig] = useState<DayAheadConfig>(defaultDayAheadConfig);
  const [retirementConfig, setRetirementConfig] = useState<RetirementConfig>(defaultRetirementConfig);
  const [capacityMarketConfig, setCapacityMarketConfig] = useState<CapacityMarketConfig>(defaultCapacityMarketConfig);
  const [procurementConfig, setProcurementConfig] = useState<ProcurementConfig>(defaultProcurementConfig);
  const [outageMcConfig, setOutageMcConfig] = useState<OutageMcConfig>(defaultOutageMcConfig);
  const [correlatedSamplingConfig, setCorrelatedSamplingConfig] = useState<CorrelatedSamplingConfig>(defaultCorrelatedSamplingConfig);
  const [rampConfig, setRampConfig] = useState<RampConfig>(defaultRampConfig);
  const [elccConfig, setElccConfig] = useState<ElccConfig>(defaultElccConfig);
  const [convergenceConfig, setConvergenceConfig] = useState<ConvergenceConfig>(defaultConvergenceConfig);
  const [lmpDecompositionConfig, setLmpDecompositionConfig] = useState<LmpDecompositionConfig>(defaultLmpDecompositionConfig);
  const [powerFlowConfig, setPowerFlowConfig] = useState<PowerFlowConfig>(defaultPowerFlowConfig);
  const [marketSimConfig, setMarketSimConfig] = useState<MarketSimConfig>(defaultMarketSimConfig());
  const [contingencyConfig, setContingencyConfig] = useState<ContingencyConfig>(defaultContingencyConfig);
  const [mgaConfig, setMgaConfig] = useState<MgaConfig>(defaultMgaConfig);
  const [merchantConfig, setMerchantConfig] = useState<MerchantConfig>(defaultMerchantConfig);
  const [ownerColumn, setOwnerColumn] = useState<string>('owner');
  const [financeConfig, setFinanceConfig] = useState<FinanceConfig>(defaultFinanceConfig);
  const [bidStrategyConfig, setBidStrategyConfig] = useState<BidStrategyConfig>(defaultBidStrategyConfig);
  const [assetSwapConfig, setAssetSwapConfig] = useState<AssetSwapConfig>(defaultAssetSwapConfig);
  const [essConfig, setEssConfig] = useState<EssConfig>(defaultEssConfig);
  const [ppaConfig, setPpaConfig] = useState<PpaConfig>(defaultPpaConfig);
  const [demandResponseConfig, setDemandResponseConfig] = useState<DemandResponseConfig>(defaultDemandResponseConfig);
  const [carbonPriceSchedule, setCarbonPriceSchedule] = useState<CarbonPriceScheduleEntry[]>([]);
  const [carbonLibrary, setCarbonLibrary] = useState<CarbonScheduleProfile[]>([]);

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
      stochasticConfig,
      securityConstrainedConfig: sclopfConfig,
      reserveConfig,
      dayAheadConfig,
      retirementConfig,
      capacityMarketConfig,
      procurementConfig,
      outageMcConfig,
      correlatedSamplingConfig,
      rampConfig,
      elccConfig,
      convergenceConfig,
      lmpDecompositionConfig,
      powerFlowConfig,
      marketSimConfig,
      contingencyConfig,
      mgaConfig,
      merchantConfig,
      bidStrategyConfig,
      assetSwapConfig,
      essConfig,
      ppaConfig,
      demandResponseConfig,
      ownerColumn,
      financeConfig,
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
    stochasticConfig,
    sclopfConfig,
    reserveConfig,
    dayAheadConfig,
    retirementConfig,
    capacityMarketConfig,
    procurementConfig,
    outageMcConfig,
    correlatedSamplingConfig,
    rampConfig,
    elccConfig,
    convergenceConfig,
    lmpDecompositionConfig,
    powerFlowConfig,
    marketSimConfig,
    contingencyConfig,
    mgaConfig,
    merchantConfig,
    bidStrategyConfig,
    assetSwapConfig,
    essConfig,
    ppaConfig,
    demandResponseConfig,
    ownerColumn,
    financeConfig,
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
      stochasticConfig: () => setStochasticConfig(preset.stochasticConfig),
      securityConstrainedConfig: () => setSclopfConfig(preset.securityConstrainedConfig),
      reserveConfig: () => setReserveConfig(preset.reserveConfig),
      dayAheadConfig: () => setDayAheadConfig(preset.dayAheadConfig),
      retirementConfig: () => setRetirementConfig(preset.retirementConfig),
      capacityMarketConfig: () => setCapacityMarketConfig(preset.capacityMarketConfig),
      procurementConfig: () => setProcurementConfig(preset.procurementConfig),
      outageMcConfig: () => setOutageMcConfig(preset.outageMcConfig),
      correlatedSamplingConfig: () => setCorrelatedSamplingConfig(preset.correlatedSamplingConfig),
      rampConfig: () => setRampConfig(preset.rampConfig),
      elccConfig: () => setElccConfig(preset.elccConfig),
      convergenceConfig: () => setConvergenceConfig(preset.convergenceConfig),
      lmpDecompositionConfig: () => setLmpDecompositionConfig(preset.lmpDecompositionConfig),
      powerFlowConfig: () => setPowerFlowConfig(preset.powerFlowConfig),
      marketSimConfig: () => setMarketSimConfig((now) => preset.marketSimConfig ?? now),
      contingencyConfig: () => setContingencyConfig(preset.contingencyConfig),
      mgaConfig: () => setMgaConfig(preset.mgaConfig),
      merchantConfig: () => setMerchantConfig(preset.merchantConfig),
      bidStrategyConfig: () => setBidStrategyConfig(preset.bidStrategyConfig),
      assetSwapConfig: () => setAssetSwapConfig(preset.assetSwapConfig),
      essConfig: () => setEssConfig(preset.essConfig),
      ppaConfig: () => setPpaConfig(preset.ppaConfig),
      demandResponseConfig: () => setDemandResponseConfig(preset.demandResponseConfig),
      twoStage: () => updateSettings({ advancedSolve }),
      iterativeExpansion: () => updateSettings({ advancedSolve }),
    };
    Object.keys(blocks).forEach((key) => write[key]?.());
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
    setStochasticConfig(scenario.stochasticConfig ?? defaultStochasticConfig());
    setSclopfConfig(scenario.securityConstrainedConfig ?? defaultSclopfConfig());
    setReserveConfig(scenario.reserveConfig ?? defaultReserveConfig());
    setDayAheadConfig({ ...defaultDayAheadConfig(), ...scenario.dayAheadConfig });
    setRetirementConfig({ ...defaultRetirementConfig(), ...scenario.retirementConfig });
    setCapacityMarketConfig({ ...defaultCapacityMarketConfig(), ...scenario.capacityMarketConfig });
    setProcurementConfig({ ...defaultProcurementConfig(), ...scenario.procurementConfig });
    setOutageMcConfig(scenario.outageMcConfig ?? defaultOutageMcConfig());
    setCorrelatedSamplingConfig(scenario.correlatedSamplingConfig ?? defaultCorrelatedSamplingConfig());
    setRampConfig(scenario.rampConfig ?? defaultRampConfig());
    setElccConfig(scenario.elccConfig ?? defaultElccConfig());
    setConvergenceConfig(scenario.convergenceConfig ?? defaultConvergenceConfig());
    setLmpDecompositionConfig(scenario.lmpDecompositionConfig ?? defaultLmpDecompositionConfig());
    setPowerFlowConfig(scenario.powerFlowConfig ?? defaultPowerFlowConfig());
    setMarketSimConfig(scenario.marketSimConfig ?? defaultMarketSimConfig());
    setContingencyConfig(scenario.contingencyConfig ?? defaultContingencyConfig());
    setMgaConfig(scenario.mgaConfig ?? defaultMgaConfig());
    setMerchantConfig(scenario.merchantConfig ?? defaultMerchantConfig());
    setBidStrategyConfig(scenario.bidStrategyConfig ?? defaultBidStrategyConfig());
    setAssetSwapConfig(scenario.assetSwapConfig ?? defaultAssetSwapConfig());
    setEssConfig(scenario.essConfig ?? defaultEssConfig());
    setPpaConfig(scenario.ppaConfig ?? defaultPpaConfig());
    setDemandResponseConfig(scenario.demandResponseConfig ?? defaultDemandResponseConfig());
    setOwnerColumn(scenario.ownerColumn ?? 'owner');
    setFinanceConfig(scenario.financeConfig ?? defaultFinanceConfig());
  }, [updateSettings, showToast]);

  return {
    maxSnapshots, setMaxSnapshots, snapshotStart, setSnapshotStart, snapshotEnd, setSnapshotEnd, snapshotWeight, setSnapshotWeight, constraints,
    setConstraints, carbonPrice, setCarbonPrice, forceLp, setForceLp, dryRun, setDryRun, pathwayConfig, setPathwayConfig, rollingConfig,
    setRollingConfig, samplingConfig, setSamplingConfig, customDsl, setCustomDsl, stochasticConfig, setStochasticConfig, sclopfConfig,
    setSclopfConfig, dayAheadConfig, setDayAheadConfig, retirementConfig, setRetirementConfig, capacityMarketConfig, setCapacityMarketConfig, procurementConfig, setProcurementConfig,
    reserveConfig, setReserveConfig, outageMcConfig, setOutageMcConfig, correlatedSamplingConfig, setCorrelatedSamplingConfig,
    rampConfig, setRampConfig, elccConfig, setElccConfig, convergenceConfig, setConvergenceConfig, lmpDecompositionConfig, setLmpDecompositionConfig,
    powerFlowConfig, setPowerFlowConfig, marketSimConfig, setMarketSimConfig, contingencyConfig, setContingencyConfig, mgaConfig, setMgaConfig,
    merchantConfig, setMerchantConfig, ownerColumn, setOwnerColumn, financeConfig, setFinanceConfig, bidStrategyConfig, setBidStrategyConfig,
    assetSwapConfig, setAssetSwapConfig, essConfig, setEssConfig, ppaConfig, setPpaConfig, demandResponseConfig, setDemandResponseConfig,
    carbonPriceSchedule, setCarbonPriceSchedule, carbonLibrary, setCarbonLibrary, captureCurrentScenario, captureChoice, applyChoice, applyScenarioConfigs,
  };
}

export type RunControls = ReturnType<typeof useRunControls>;
