import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { AppSettings } from 'app/project_settings/logic/types';
import { readCustomDslFromModel } from 'market/policy/constraints/logic/custom';
import { defaultPathwayConfig } from 'structure/horizon/logic/pathway';
import { defaultRollingConfig } from 'structure/horizon/logic/rolling';
import { defaultSamplingConfig } from 'structure/horizon/logic/sampling';
import { DEFAULT_CONSTRAINTS, RUN_WINDOW } from 'app/constants';
import { ScenarioCatalog, ScenarioPreset, WorkbookModel } from 'app/types';
import { snapshotMaxFromWorkbook } from 'app/utils/helpers';
import { useDialog } from 'app/components/Dialog';
import { useToast } from 'app/components/Toast';
import { readCarbonLibraryFromModel } from 'market/policy/carbon/carbon_pricing/logic/carbonLibrary';
import { filenameForScenario } from './logic/scenarioFilename';
import {
  buildScenarioPreset, defaultAssetSwapConfig, defaultBidStrategyConfig, defaultContingencyConfig, defaultConvergenceConfig,
  defaultCorrelatedSamplingConfig, defaultDemandResponseConfig, defaultElccConfig, defaultEssConfig, defaultFinanceConfig,
  defaultLmpDecompositionConfig, defaultMerchantConfig, defaultMgaConfig, defaultOutageMcConfig, defaultPowerFlowConfig, defaultPpaConfig,
  defaultRampConfig, defaultCapacityMarketConfig, defaultProcurementConfig, defaultDayAheadConfig, defaultReserveConfig, defaultScenarioCatalog, defaultSclopfConfig,
  defaultStochasticConfig, readScenarioCatalogFromModel, defaultMarketSimConfig,
} from './logic/scenarios';
import { defaultRetirementConfig } from 'app/retirement/logic/config';
import type { RunControls } from './useRunControls';
import { blocksToKeep, type RunStart } from 'run/queue/logic/runChoice';

/** The saved scenarios, which one is active, and the file name that follows it. */
export function useScenarios({
  runControls, settings, setStatus,
}: {
  runControls: RunControls;
  settings: AppSettings;
  setStatus: (status: string) => void;
}) {
  const { showToast } = useToast();
  const { prompt: promptDialog } = useDialog();
  const { maxSnapshots, setCustomDsl, setCarbonLibrary, captureCurrentScenario, captureChoice, applyChoice, applyScenarioConfigs } = runControls;

  const [scenarioCatalog, setScenarioCatalog] = useState<ScenarioCatalog>(() => defaultScenarioCatalog({
    snapshotStart: RUN_WINDOW.initialSnapshotStart,
    snapshotEnd: RUN_WINDOW.defaultSnapshotEnd,
    snapshotWeight: RUN_WINDOW.defaultSnapshotWeight,
    carbonPrice: 0,
    carbonPriceSchedule: [],
    discountRate: settings.discountRate,
    forceLp: false,
    enableLoadShedding: settings.enableLoadShedding,
    loadSheddingCost: settings.loadSheddingCost,
    pathwayConfig: defaultPathwayConfig(),
    rollingConfig: defaultRollingConfig(),
    samplingConfig: defaultSamplingConfig(),
    stochasticConfig: defaultStochasticConfig(),
    securityConstrainedConfig: defaultSclopfConfig(),
    reserveConfig: defaultReserveConfig(),
    dayAheadConfig: defaultDayAheadConfig(),
    retirementConfig: defaultRetirementConfig(),
    capacityMarketConfig: defaultCapacityMarketConfig(),
    procurementConfig: defaultProcurementConfig(),
    outageMcConfig: defaultOutageMcConfig(),
    correlatedSamplingConfig: defaultCorrelatedSamplingConfig(),
    rampConfig: defaultRampConfig(),
    elccConfig: defaultElccConfig(),
    convergenceConfig: defaultConvergenceConfig(),
    lmpDecompositionConfig: defaultLmpDecompositionConfig(),
    powerFlowConfig: defaultPowerFlowConfig(),
    marketSimConfig: defaultMarketSimConfig(),
    contingencyConfig: defaultContingencyConfig(),
    mgaConfig: defaultMgaConfig(),
    merchantConfig: defaultMerchantConfig(),
    bidStrategyConfig: defaultBidStrategyConfig(),
    assetSwapConfig: defaultAssetSwapConfig(),
    essConfig: defaultEssConfig(),
    ppaConfig: defaultPpaConfig(),
    demandResponseConfig: defaultDemandResponseConfig(),
    ownerColumn: 'owner',
    financeConfig: defaultFinanceConfig(),
    constraints: DEFAULT_CONSTRAINTS,
  }));

  const activeScenario = useMemo(
    () => scenarioCatalog.scenarios.find((scenario) => scenario.id === scenarioCatalog.activeScenarioId) ?? null,
    [scenarioCatalog],
  );

  const scenarioDirty = useMemo(() => {
    if (!activeScenario) return false;
    return JSON.stringify(captureCurrentScenario({
      id: activeScenario.id,
      label: activeScenario.label,
      notes: activeScenario.notes,
      modelOverrides: activeScenario.modelOverrides,
    })) !== JSON.stringify(activeScenario);
  }, [activeScenario, captureCurrentScenario]);

  /** Label of the active scenario that came in with the loaded project (it does not rename the project). */
  const loadedScenarioLabelRef = useRef<string | null>(null);

  const [filename, setFilename] = useState('ragnarok_case.xlsx');
  /** The name the session holds the project under. `filename` is what the screen shows and offers for saving: it follows the active scenario. */
  const projectNameRef = useRef('');
  // The working-file name tracks the ACTIVE scenario, except the one a loaded project brings: that keeps the project's name.
  // Otherwise:
  // (`{scenario}_{ISO-T}.xlsx`) — not just at model load. Creating, renaming or
  // switching the active scenario mints a fresh name; when the current name
  // already carries this scenario's stem it is kept, so the timestamp stays the
  // creation time (reloads/restores don't re-stamp).
  useEffect(() => {
    const label = activeScenario?.label?.trim();
    if (!label) return;
    const loadedLabel = loadedScenarioLabelRef.current;
    loadedScenarioLabelRef.current = null;
    setFilename((current) => filenameForScenario(current, label, loadedLabel));
  }, [activeScenario?.label]);

  const applyScenarioPreset = useCallback((scenario: ScenarioPreset) => {
    setScenarioCatalog((current) => ({
      ...current,
      activeScenarioId: scenario.id,
    }));
    applyScenarioConfigs(scenario, maxSnapshots);
    setStatus(`Applied scenario: ${scenario.label}`);
    showToast(`Scenario applied: ${scenario.label}`, 'success');
  }, [applyScenarioConfigs, maxSnapshots, setStatus, showToast]);

  // Adopt the model-derived state of a project that was swapped in WITHOUT going
  // through resetForNewModel (Import Project / History import): the DSL box, the
  // carbon-schedule library, the scenario catalogue and the ACTIVE scenario's
  // run-mode configs. Without it they kept describing the previous project and
  // the next export/scenario edit would write the old ones into the new model.
  const applyProjectConfigFromModel = useCallback((source: WorkbookModel) => {
    setCustomDsl(readCustomDslFromModel(source));
    setCarbonLibrary(readCarbonLibraryFromModel(source));
    const catalog = readScenarioCatalogFromModel(source);
    if (catalog.scenarios.length === 0) return;
    setScenarioCatalog(catalog);
    const active = catalog.scenarios.find((row) => row.id === catalog.activeScenarioId) ?? catalog.scenarios[0];
    applyScenarioConfigs(active, snapshotMaxFromWorkbook(source.snapshots));
  }, [applyScenarioConfigs, setCarbonLibrary, setCustomDsl]);

  const handleSelectScenario = (scenarioId: string) => {
    const scenario = scenarioCatalog.scenarios.find((row) => row.id === scenarioId);
    if (!scenario) return;
    applyScenarioPreset(scenario);
  };

  const handleDuplicateScenario = () => {
    if (!activeScenario) return;
    const duplicate = buildScenarioPreset({
      ...activeScenario,
      id: undefined,
      label: `${activeScenario.label} copy`,
    });
    setScenarioCatalog((current) => ({
      activeScenarioId: duplicate.id,
      scenarios: [...current.scenarios, duplicate],
    }));
    showToast(`Scenario duplicated: ${duplicate.label}`, 'success');
  };

  const handleUpdateActiveScenarioFromCurrent = () => {
    if (!activeScenario) return;
    const updated = captureCurrentScenario({
      id: activeScenario.id,
      label: activeScenario.label,
      notes: activeScenario.notes,
      // "Update from current" refreshes SETTINGS from live controls but keeps the
      // scenario's model overrides (capacity, etc.) — they aren't live controls.
      modelOverrides: activeScenario.modelOverrides,
    });
    setScenarioCatalog((current) => ({
      ...current,
      scenarios: current.scenarios.map((scenario) => (
        scenario.id === activeScenario.id ? updated : scenario
      )),
    }));
    setStatus(`Updated scenario: ${activeScenario.label}`);
    showToast(`Scenario updated: ${activeScenario.label}`, 'success');
  };

  const handleDeleteScenario = () => {
    if (!activeScenario || scenarioCatalog.scenarios.length <= 1) return;
    const remaining = scenarioCatalog.scenarios.filter((scenario) => scenario.id !== activeScenario.id);
    const nextActive = remaining[0] ?? null;
    setScenarioCatalog({
      activeScenarioId: nextActive?.id ?? null,
      scenarios: remaining,
    });
    if (nextActive) applyScenarioPreset(nextActive);
  };

  const handleRenameScenario = (scenarioId: string, label: string) => {
    setScenarioCatalog((current) => ({
      ...current,
      scenarios: current.scenarios.map((scenario) => (
        scenario.id === scenarioId
          ? { ...scenario, label: label.trim() || scenario.label }
          : scenario
      )),
    }));
  };

  const handleScenarioNotesChange = (scenarioId: string, notes: string) => {
    setScenarioCatalog((current) => ({
      ...current,
      scenarios: current.scenarios.map((scenario) => (
        scenario.id === scenarioId
          ? { ...scenario, notes }
          : scenario
      )),
    }));
  };

  // Add the current run configuration as a named scenario. From the run box (`start`) it is that of its choice. It becomes the active one only when
  // the settings of the project are the same as its own: a choice that switched something on leaves the project without it. False when no name was given.
  const handleAddScenarioFromConsole = useCallback(async (start?: RunStart): Promise<boolean> => {
    const nextIndex = scenarioCatalog.scenarios.length + 1;
    const label = (await promptDialog('Name this scenario', {
      title: 'Add as scenario', defaultValue: `Scenario ${nextIndex}`, confirmText: 'Add',
    }))?.trim();
    if (!label) return false;
    const scenario = start ? captureChoice(start, { label, notes: '' }).preset : captureCurrentScenario({ label, notes: '' });
    if (start) applyChoice(start);
    const isLive = !start || Object.keys(blocksToKeep(start.blocks)).length === Object.keys(start.blocks).length;
    setScenarioCatalog((current) => ({ activeScenarioId: isLive ? scenario.id : current.activeScenarioId, scenarios: [...current.scenarios, scenario] }));
    setStatus(`Added scenario: ${scenario.label}`);
    showToast(`Scenario added: ${scenario.label}`, 'success');
    return true;
  }, [scenarioCatalog.scenarios.length, promptDialog, captureCurrentScenario, captureChoice, applyChoice, setStatus, showToast]);

  return {
    scenarioCatalog, setScenarioCatalog, activeScenario, scenarioDirty, loadedScenarioLabelRef, filename, setFilename, projectNameRef, applyProjectConfigFromModel,
    handleSelectScenario, handleDuplicateScenario, handleUpdateActiveScenarioFromCurrent, handleDeleteScenario, handleRenameScenario,
    handleScenarioNotesChange, handleAddScenarioFromConsole,
  };
}

export type Scenarios = ReturnType<typeof useScenarios>;
