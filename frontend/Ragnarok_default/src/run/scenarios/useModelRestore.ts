import { useCallback, useRef } from 'react';
import { RUN_WINDOW } from 'app/constants';
import type { AppSettings } from 'app/project_settings/logic/types';
import { windowOfControls } from 'app/session/logic/sessionStore';
import type { LiveControls, ModelRestore } from 'app/session/modelRestore';
import type { ScenarioCatalog } from 'app/types';
import { snapshotMaxFromWorkbook } from 'app/utils/helpers';
import { readCarbonLibraryFromModel } from 'market/policy/carbon/carbon_pricing/logic/carbonLibrary';
import { readCustomDslFromModel } from 'market/policy/constraints/logic/custom';
import type { ShownRun } from 'results/results/analytics/useShownRun';
import { getDefaultSelectedPeriod, readPathwayConfigFromModel } from 'structure/horizon/logic/pathway';
import { normalizeRollingConfig, readRollingConfigFromModel } from 'structure/horizon/logic/rolling';
import { normalizeSamplingConfig, readSamplingConfigFromModel } from 'structure/horizon/logic/sampling';
import { scenarioFilename } from './logic/scenarioFilename';
import { buildScenarioPreset, readScenarioCatalogFromModel } from './logic/scenarios';
import type { RunControls } from './useRunControls';
import type { Scenarios } from './useScenarios';

/** What a loaded model and the saved run controls set: run window, run modes, scenarios, name, shown results. The session calls it. */
export function useModelRestore({
  runControls, scenarios, shownRun, settings,
}: {
  runControls: RunControls;
  scenarios: Scenarios;
  shownRun: ShownRun;
  settings: AppSettings;
}): ModelRestore {
  const {
    maxSnapshots, setMaxSnapshots, snapshotStart, setSnapshotStart, snapshotEnd, setSnapshotEnd, snapshotWeight, setSnapshotWeight, constraints,
    setConstraints, carbonPrice, setCarbonPrice, forceLp, setForceLp, dryRun, setDryRun, pathwayConfig, setPathwayConfig, rollingConfig, setRollingConfig,
    samplingConfig, setSamplingConfig, setCustomDsl, stochasticConfig, sclopfConfig, dayAheadConfig, retirementConfig, capacityMarketConfig, procurementConfig, reserveConfig,
    outageMcConfig, correlatedSamplingConfig, rampConfig, elccConfig, convergenceConfig, lmpDecompositionConfig, powerFlowConfig, marketSimConfig,
    contingencyConfig, mgaConfig, merchantConfig, ownerColumn, financeConfig, bidStrategyConfig, assetSwapConfig, essConfig, ppaConfig,
    demandResponseConfig, carbonPriceSchedule, setCarbonPriceSchedule, setCarbonLibrary, captureCurrentScenario, applyScenarioConfigs,
  } = runControls;
  const { setScenarioCatalog, loadedScenarioLabelRef, filename, setFilename, projectNameRef } = scenarios;
  const { setResults, setResultsModel, setAnalyticsFocus, setChartSections, setHydratedRunSeries, setValidateResult } = shownRun;

  const openModel = useCallback<ModelRestore['openModel']>((nextModel, { name, restored, keepRunModes }) => {
    // Resolve the model's OWN active scenario up front — it both names the working
    // file and is mirrored into the session meta so the topbar and the backend
    // record agree. Use the imported scenario (null when the model carried none),
    // NOT the synthetic "Base case" fallback, so a scenario-less model → "untitled".
    const nextScenarioCatalog = readScenarioCatalogFromModel(nextModel);
    const activeImportedScenario = nextScenarioCatalog.scenarios.find(
      (scenario) => scenario.id === nextScenarioCatalog.activeScenarioId,
    ) ?? null;
    // The working-model name is ALWAYS `{scenario||untitled}_{ISO-T}.xlsx`. A fresh
    // load (import/build/demo/open) mints the name now; a RESTORE (boot, stored
    // run) keeps the name it was saved under, so the stamp
    // reflects when the model was created, not when it reloaded.
    const builtFilename = restored && name && name.trim()
      ? name
      : scenarioFilename(activeImportedScenario?.label);

    const apply = () => {
      const snapshotMax = snapshotMaxFromWorkbook(nextModel.snapshots);
      const nextPathway = readPathwayConfigFromModel(nextModel);
      const nextRolling = readRollingConfigFromModel(nextModel);
      const nextSampling = readSamplingConfigFromModel(nextModel);
      setCustomDsl(readCustomDslFromModel(nextModel));
      setCarbonLibrary(readCarbonLibraryFromModel(nextModel));
      setMaxSnapshots(snapshotMax);
      setSnapshotEnd(snapshotMax);
      setSnapshotStart(RUN_WINDOW.initialSnapshotStart);
      setResults(null);
      setResultsModel(null);
      setHydratedRunSeries(null);
      // Run history is session-scoped: it survives model swaps (new/demo/workbook/
      // project open) so prior runs stay available for comparison, and is only
      // emptied when the user clicks "Clear all" or reloads/closes Ragnarok (the
      // list lives in in-memory React state and is never persisted). Each entry
      // carries its own topology + results snapshot, so it stays self-contained
      // even after the live model is replaced. Do NOT clear it here.
      // A restore/rehydrate keeps the state it just restored;
      // a fresh load of a different model starts from a clean view.
      if (!restored) {
        setChartSections([]);
        setAnalyticsFocus({ type: 'system' });
      }
      setValidateResult(null);
      const fallbackPathway = {
        ...nextPathway,
        selectedPeriod: getDefaultSelectedPeriod(nextPathway),
      };
      const fallbackRolling = normalizeRollingConfig(nextRolling);
      const fallbackSampling = normalizeSamplingConfig(nextSampling);
      const fallbackBase = buildScenarioPreset({
        id: 'scenario-base',
        label: 'Base case',
        snapshotStart: RUN_WINDOW.initialSnapshotStart,
        snapshotEnd: snapshotMax,
        snapshotWeight,
        carbonPrice,
        carbonPriceSchedule,
        discountRate: settings.discountRate,
        forceLp,
        enableLoadShedding: settings.enableLoadShedding,
        loadSheddingCost: settings.loadSheddingCost,
        pathwayConfig: fallbackPathway,
        rollingConfig: fallbackRolling,
        samplingConfig: fallbackSampling,
        constraints,
        // A scenario-less load resets the mode configs to their defaults (omitted
        // here); an in-place refresh of the SAME model keeps the live ones.
        ...(keepRunModes ? {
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
        } : {}),
      });
      const fallbackScenarioCatalog: ScenarioCatalog = {
        activeScenarioId: fallbackBase.id,
        scenarios: [fallbackBase],
      };
      const catalogToApply = nextScenarioCatalog.scenarios.length > 0
        ? nextScenarioCatalog
        : fallbackScenarioCatalog;
      const activeScenarioToApply = activeImportedScenario
        ?? catalogToApply.scenarios.find((scenario) => scenario.id === catalogToApply.activeScenarioId)
        ?? null;

      if (activeScenarioToApply && !keepRunModes) {
        // Every run-mode config of the model's active scenario becomes live state
        // (not just window / carbon / pathway) so a loaded model never inherits the
        // previous model's stochastic / SCLOPF / reserve / ESS / ... settings.
        applyScenarioConfigs(activeScenarioToApply, snapshotMax);
      } else {
        setPathwayConfig(fallbackPathway);
        setRollingConfig(fallbackRolling);
        setSamplingConfig(fallbackSampling);
      }
      loadedScenarioLabelRef.current = activeScenarioToApply?.label?.trim() ?? null;
      setScenarioCatalog(catalogToApply);
      setFilename(builtFilename);
      projectNameRef.current = builtFilename;
    };
    return { filename: builtFilename, scenarioName: activeImportedScenario?.label ?? '', apply };
  }, [
    settings.discountRate, settings.enableLoadShedding, settings.loadSheddingCost, setCustomDsl, setCarbonLibrary, setMaxSnapshots, setSnapshotEnd,
    setSnapshotStart, setResults, setResultsModel, setHydratedRunSeries, setValidateResult, snapshotWeight, carbonPrice, carbonPriceSchedule, forceLp,
    constraints, stochasticConfig, sclopfConfig, dayAheadConfig, retirementConfig, capacityMarketConfig, procurementConfig, reserveConfig, outageMcConfig,
    correlatedSamplingConfig, rampConfig, elccConfig, convergenceConfig, lmpDecompositionConfig, powerFlowConfig, marketSimConfig, contingencyConfig,
    mgaConfig, merchantConfig, bidStrategyConfig, assetSwapConfig, essConfig, ppaConfig, demandResponseConfig, ownerColumn, financeConfig,
    loadedScenarioLabelRef, setScenarioCatalog, setFilename, projectNameRef, setChartSections, setAnalyticsFocus, applyScenarioConfigs, setPathwayConfig,
    setRollingConfig, setSamplingConfig,
  ]);

  // The run window follows the axis only when it covered the whole old axis.
  const windowRef = useRef({ max: maxSnapshots, end: snapshotEnd });
  windowRef.current = { max: maxSnapshots, end: snapshotEnd };
  const refreshModel = useCallback<ModelRestore['refreshModel']>((saved) => {
    const nextMax = snapshotMaxFromWorkbook(saved.snapshots);
    const { max: prevMax, end: prevEnd } = windowRef.current;
    setMaxSnapshots(nextMax);
    setSnapshotEnd(prevEnd >= prevMax ? nextMax : Math.min(prevEnd, nextMax));
    setSnapshotStart((start) => Math.min(start, Math.max(0, nextMax - 1)));
    const nextCatalog = readScenarioCatalogFromModel(saved);
    if (nextCatalog.scenarios.length > 0) {
      loadedScenarioLabelRef.current = nextCatalog.scenarios.find((s) => s.id === nextCatalog.activeScenarioId)?.label?.trim() ?? null;
      setScenarioCatalog(nextCatalog);
    }
    setCustomDsl(readCustomDslFromModel(saved));
    setCarbonLibrary(readCarbonLibraryFromModel(saved));
  }, [setMaxSnapshots, setSnapshotEnd, setSnapshotStart, loadedScenarioLabelRef, setScenarioCatalog, setCustomDsl, setCarbonLibrary]);

  const applyControls = useCallback<ModelRestore['applyControls']>((controls, { modelSnapshots, withWindow }) => {
    setCarbonPrice(controls.carbonPrice);
    setCarbonPriceSchedule((controls.carbonPriceSchedule ?? []).map((r) => ({ ...r })));
    setSnapshotWeight(controls.snapshotWeight);
    if (withWindow) {
      // The persisted scenario carries EVERY run-mode config (stochastic,
      // SCLOPF, reserve, ramp, MGA, ESS, ...), which the fields below do
      // not. Apply it first; the explicit fields then win where they overlap.
      const runWindow = windowOfControls(controls, modelSnapshots);
      if (controls.scenario) applyScenarioConfigs({ ...controls.scenario, ...runWindow }, modelSnapshots);
      setSnapshotStart(runWindow.snapshotStart);
      setSnapshotEnd(runWindow.snapshotEnd);
    }
    setForceLp(controls.forceLp);
    if (typeof controls.dryRun === 'boolean') setDryRun(controls.dryRun);
    if (controls.constraints) setConstraints(controls.constraints);
    // Re-apply the last live rolling/pathway AFTER the model was opened, so a
    // restored scenario's defaults can't quietly flip them back.
    if (controls.rollingConfig) setRollingConfig(normalizeRollingConfig(controls.rollingConfig));
    if (controls.samplingConfig) setSamplingConfig(normalizeSamplingConfig(controls.samplingConfig));
    if (controls.pathwayConfig) setPathwayConfig(controls.pathwayConfig);
  }, [
    setCarbonPrice, setCarbonPriceSchedule, setSnapshotWeight, applyScenarioConfigs, setSnapshotStart, setSnapshotEnd, setForceLp, setDryRun,
    setConstraints, setRollingConfig, setSamplingConfig, setPathwayConfig,
  ]);

  // captureCurrentScenario changes with every live control, run-mode configs
  // included, so any of them gives a new function here and is saved.
  const captureControls = useCallback((): LiveControls => ({
    carbonPrice, carbonPriceSchedule, snapshotStart, snapshotEnd, snapshotWeight, forceLp, dryRun,
    constraints, rollingConfig, samplingConfig, pathwayConfig,
    scenario: captureCurrentScenario(),
  }), [
    carbonPrice, carbonPriceSchedule, snapshotStart, snapshotEnd, snapshotWeight, forceLp, dryRun, constraints, rollingConfig, samplingConfig,
    pathwayConfig, captureCurrentScenario,
  ]);

  const renameProject = useCallback((name: string) => {
    setFilename(name);
    projectNameRef.current = name;
  }, [setFilename, projectNameRef]);

  return { openModel, refreshModel, applyControls, captureControls, filename, projectNameRef, renameProject };
}
