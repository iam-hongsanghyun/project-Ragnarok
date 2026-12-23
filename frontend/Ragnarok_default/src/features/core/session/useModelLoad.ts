import { useCallback, useRef } from 'react';
import { adoptProjectAppState, disarmAppStateCapture, withoutAppStateSheet } from 'features/core/settings/logic/appState';
import { formatCostBasisMigration } from 'features/core/settings/logic/costBasisMigration';
import { refreshSettingProblems } from 'features/core/settings/logic/settingProblems';
import type { AppSettings } from 'features/core/settings/logic/types';
import { stripSeriesSheets } from 'features/model/workbook/logic/sheets';
import { readCustomDslFromModel } from 'features/modules/constraints/logic/custom';
import type { ShownRun } from 'features/results/useShownRun';
import { getDefaultSelectedPeriod, readPathwayConfigFromModel } from 'features/run/options/logic/pathway';
import { normalizeRollingConfig, readRollingConfigFromModel } from 'features/run/options/logic/rolling';
import { normalizeSamplingConfig, readSamplingConfigFromModel } from 'features/run/options/logic/sampling';
import { readCarbonLibraryFromModel } from 'features/run/scenarios/logic/carbonLibrary';
import { scenarioFilename } from 'features/run/scenarios/logic/scenarioFilename';
import { buildScenarioPreset, readScenarioCatalogFromModel } from 'features/run/scenarios/logic/scenarios';
import type { RunControls } from 'features/run/scenarios/useRunControls';
import type { Scenarios } from 'features/run/scenarios/useScenarios';
import { RUN_WINDOW } from 'lib/constants';
import { ScenarioCatalog, WorkbookModel } from 'lib/types';
import { snapshotMaxFromWorkbook } from 'lib/utils/helpers';
import { needsCostBasisMigration, normalizeInputDatesToIso } from 'lib/workbook/workbook';
import { useDialog } from 'shared/components/Dialog';
import { acknowledgeCostBasisMigration, getSessionFullModel, getSessionMeta, isSeriesSheet, putSessionModel } from './api/session';
import type { CostBasisMigration } from './api/session';
import type { WorkingModel } from './useWorkingModel';

/** Replacing the working model: a new one, the one the session holds, or its static sheets after a change on the server. */
export function useModelLoad({
  workingModel, runControls, scenarios, shownRun, settings,
}: {
  workingModel: WorkingModel;
  runControls: RunControls;
  scenarios: Scenarios;
  shownRun: ShownRun;
  settings: AppSettings;
}) {
  const { alert: alertDialog } = useDialog();
  const { setModel, clearHistory, trackModelPush, userLoadedRef, setSessionSeriesCounts, refreshSeriesCounts } = workingModel;
  const {
    maxSnapshots, setMaxSnapshots, setSnapshotStart, snapshotEnd, setSnapshotEnd, snapshotWeight, constraints, carbonPrice, forceLp,
    setPathwayConfig, setRollingConfig, setSamplingConfig, setCustomDsl, stochasticConfig, sclopfConfig, dayAheadConfig, retirementConfig, capacityMarketConfig, reserveConfig, outageMcConfig,
    correlatedSamplingConfig, rampConfig, elccConfig, convergenceConfig, lmpDecompositionConfig, powerFlowConfig, marketSimConfig, contingencyConfig,
    mgaConfig, merchantConfig, ownerColumn, financeConfig, bidStrategyConfig, assetSwapConfig, essConfig, ppaConfig, demandResponseConfig,
    carbonPriceSchedule, setCarbonLibrary, applyScenarioConfigs,
  } = runControls;
  const { setScenarioCatalog, loadedScenarioLabelRef, setFilename, projectNameRef } = scenarios;
  const { setResults, setResultsModel, setAnalyticsFocus, setChartSections, setHydratedRunSeries, setValidateResult } = shownRun;

  // ── Cost-basis migration notice ─────────────────────────────────────────
  // An OLD Ragnarok workbook (overnight price in `capital_cost`) is migrated ONCE by the server when it
  // is loaded: the number moves to PyPSA's `overnight_cost`. Show what changed, once, then acknowledge
  // it so the server stops returning it. `refresh` re-reads the migrated static sheets: the copy the
  // browser holds was parsed before the migration and would otherwise be pushed back over it.
  const refreshFromSessionRef = useRef<() => Promise<void>>(async () => undefined);
  const presentedMigrationRef = useRef('');
  const presentCostBasisMigration = useCallback(async (
    report: CostBasisMigration | undefined,
    opts?: { refresh?: boolean },
  ) => {
    if (!report) return;
    const key = JSON.stringify([report.changedRows.length, report.discountRate, report.changedRows[0]?.name ?? '']);
    if (presentedMigrationRef.current === key) return;
    presentedMigrationRef.current = key;
    if (opts?.refresh) await refreshFromSessionRef.current();
    await alertDialog(formatCostBasisMigration(report), { title: 'Costs moved to PyPSA semantics' });
    await acknowledgeCostBasisMigration();
  }, [alertDialog]);

  const resetForNewModel = useCallback((
    nextModel: WorkbookModel,
    name?: string,
    // pushToSession:false = the model is already in the session (restore/rehydrate).
    // keepRunModes:true = the SAME model was refreshed in place (server-side edit):
    // the user's live run-mode configs stay; otherwise the model's active scenario
    // (or defaults when it carries none) defines them.
    opts?: { pushToSession?: boolean; keepRunModes?: boolean },
  ) => {
    // A load replaces the working model: nothing before it may be undone.
    clearHistory();
    userLoadedRef.current = true;
    // The browser's settings are about to become this project's (features/core/settings/logic): stop writing them until adopted.
    disarmAppStateCapture();
    // The backend session is the source of truth for the working model. Every
    // load path funnels through here, so mirror the model into the session once
    // per load (not per edit — that per-keystroke full-model serialisation is
    // what spiked the heap). Skip when we are *restoring from* the session on
    // boot (the model is already there).
    // Single choke point: every temporal sheet in the incoming model becomes
    // ISO-`T` with `snapshot` leading, no matter which path the model came in
    // through (workbook import, project import, demo, plugin preview, history
    // restore, …). Idempotent — a second call on already-canonical data is a
    // no-op, so callers that pre-normalise with a project-specific dateFormat
    // (e.g. handleImportProject) stay correct.
    normalizeInputDatesToIso(nextModel, settings.dateFormat);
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
    // run — `pushToSession:false`) keeps the name it was saved under, so the stamp
    // reflects when the model was created, not when it reloaded.
    const isRestore = opts?.pushToSession === false;
    const builtFilename = isRestore && name && name.trim()
      ? name
      : scenarioFilename(activeImportedScenario?.label);
    // Push the FULL (normalised) model to the backend session — the source of
    // truth. Done once per load (not per edit). Skipped when restoring FROM the
    // session on boot (it's already there).
    if (opts?.pushToSession !== false) {
      void trackModelPush(putSessionModel(nextModel, {
        filename: builtFilename,
        scenarioName: activeImportedScenario?.label ?? '',
        // A workbook with Ragnarok's own sheets but no schema stamp is an OLD Ragnarok file: the server
        // migrates it once. A plain PyPSA workbook is already on PyPSA's cost semantics.
        origin: needsCostBasisMigration(nextModel) ? 'legacy' : undefined,
        discountRate: settings.discountRate,
      }).then((meta) => {
        void presentCostBasisMigration(meta.costBasisMigration, { refresh: true });
        // The model is in the session with its own settings (or the current ones): adopt them.
        void adoptProjectAppState();
        return meta;
      }).catch((error: unknown) => {
        void adoptProjectAppState(); // re-arm on the session's current project
        throw error;
      }));
    } else {
      void adoptProjectAppState();
    }
    const snapshotMax = snapshotMaxFromWorkbook(nextModel.snapshots);
    const nextPathway = readPathwayConfigFromModel(nextModel);
    const nextRolling = readRollingConfigFromModel(nextModel);
    const nextSampling = readSamplingConfigFromModel(nextModel);
    setCustomDsl(readCustomDslFromModel(nextModel));
    setCarbonLibrary(readCarbonLibraryFromModel(nextModel));
    setMaxSnapshots(snapshotMax);
    setSnapshotEnd(snapshotMax);
    setSnapshotStart(RUN_WINDOW.initialSnapshotStart);
    // React holds only the small static sheets; the heavy time-series stay in
    // the backend session and are paged into the grid on demand. Record the
    // incoming model's series-sheet row counts so the Model tree still lists
    // them (and the table can lazy-load them) even though they're stripped here.
    const incomingSeriesCounts: Record<string, number> = {};
    for (const [sheetName, rows] of Object.entries(nextModel)) {
      if (isSeriesSheet(sheetName) && Array.isArray(rows) && rows.length > 0) {
        incomingSeriesCounts[sheetName] = rows.length;
      }
    }
    setSessionSeriesCounts(incomingSeriesCounts);
    setModel(stripSeriesSheets(withoutAppStateSheet(nextModel)));
    setResults(null);
    setResultsModel(null);
    setHydratedRunSeries(null);
    // Run history is session-scoped: it survives model swaps (new/demo/workbook/
    // project open) so prior runs stay available for comparison, and is only
    // emptied when the user clicks "Clear all" or reloads/closes Ragnarok (the
    // list lives in in-memory React state and is never persisted). Each entry
    // carries its own topology + results snapshot, so it stays self-contained
    // even after the live model is replaced. Do NOT clear it here.
    // A restore/rehydrate (pushToSession:false) keeps the state it just restored;
    // a fresh load of a different model starts from a clean view.
    if (opts?.pushToSession !== false) {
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
    const keepModes = opts?.keepRunModes === true;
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
      ...(keepModes ? {
        stochasticConfig,
        securityConstrainedConfig: sclopfConfig,
        reserveConfig,
        dayAheadConfig,
        retirementConfig,
        capacityMarketConfig,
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

    if (activeScenarioToApply && !keepModes) {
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
    if (isRestore) {
      // A project file or an example is opened under the name of the file; the session may hold it under its own.
      void (async () => {
        const meta = await getSessionMeta().catch(() => null);
        if (meta?.filename) projectNameRef.current = meta.filename;
      })();
    }
  }, [
    clearHistory, userLoadedRef, settings.dateFormat, settings.discountRate, settings.enableLoadShedding, settings.loadSheddingCost, setCustomDsl,
    setCarbonLibrary, setMaxSnapshots, setSnapshotEnd, setSnapshotStart, setSessionSeriesCounts, setModel, setResults, setResultsModel,
    setHydratedRunSeries, setValidateResult, snapshotWeight, carbonPrice, carbonPriceSchedule, forceLp, constraints, stochasticConfig, sclopfConfig,
    dayAheadConfig, retirementConfig, capacityMarketConfig, reserveConfig, outageMcConfig, correlatedSamplingConfig, rampConfig, elccConfig, convergenceConfig, lmpDecompositionConfig, powerFlowConfig,
    marketSimConfig, contingencyConfig, mgaConfig, merchantConfig, bidStrategyConfig, assetSwapConfig, essConfig, ppaConfig, demandResponseConfig,
    ownerColumn, financeConfig, loadedScenarioLabelRef, setScenarioCatalog, setFilename, projectNameRef, trackModelPush, presentCostBasisMigration, setChartSections,
    setAnalyticsFocus, applyScenarioConfigs, setPathwayConfig, setRollingConfig, setSamplingConfig,
  ]);

  // Reload the editor after a server-side session mutation (retarget/forecast):
  // rehydrate static sheets (incl. snapshots) WITHOUT re-pushing (that would
  // clobber the server's series), and relearn the session's temporal sheets.
  const reloadSessionModel = useCallback(async () => {
    const [saved, meta] = await Promise.all([getSessionFullModel({ staticOnly: true }).catch(() => null), getSessionMeta().catch(() => null)]);
    if (saved) resetForNewModel(saved, meta?.filename ?? undefined, { pushToSession: false, keepRunModes: true });
    void refreshSettingProblems();
    await refreshSeriesCounts();
  }, [resetForNewModel, refreshSeriesCounts]);

  // NOTE: there is ONE boot path for rehydrating the editor from a session that
  // already holds a model (`useSessionRestore`). A second
  // mount-time effect used to do the same thing and raced it, each calling
  // resetForNewModel and the loser's controls winning at random.

  // Refresh the browser's static mirror after someone ELSE edited the session (an
  // agent over MCP, or the server for a section that saves its rows itself): swap in the new static sheets but KEEP everything the edit
  // did not touch - results, run window, run-mode configs, scenarios - instead of
  // treating it as a new model load. The run window follows the axis only when it
  // covered the whole old axis.
  const windowRef = useRef({ max: maxSnapshots, end: snapshotEnd });
  windowRef.current = { max: maxSnapshots, end: snapshotEnd };
  const refreshStaticFromSession = useCallback(async () => {
    const saved = await getSessionFullModel({ staticOnly: true }).catch(() => null);
    if (!saved) return;
    normalizeInputDatesToIso(saved, settings.dateFormat);
    const nextMax = snapshotMaxFromWorkbook(saved.snapshots);
    const { max: prevMax, end: prevEnd } = windowRef.current;
    setMaxSnapshots(nextMax);
    setSnapshotEnd(prevEnd >= prevMax ? nextMax : Math.min(prevEnd, nextMax));
    setSnapshotStart((start) => Math.min(start, Math.max(0, nextMax - 1)));
    setModel(stripSeriesSheets(saved));
    clearHistory();
    userLoadedRef.current = true;
    const nextCatalog = readScenarioCatalogFromModel(saved);
    if (nextCatalog.scenarios.length > 0) {
      loadedScenarioLabelRef.current = nextCatalog.scenarios.find((s) => s.id === nextCatalog.activeScenarioId)?.label?.trim() ?? null;
      setScenarioCatalog(nextCatalog);
    }
    setCustomDsl(readCustomDslFromModel(saved));
    setCarbonLibrary(readCarbonLibraryFromModel(saved));
    void refreshSettingProblems();
    await refreshSeriesCounts();
  }, [
    settings.dateFormat, setMaxSnapshots, setSnapshotEnd, setSnapshotStart, setModel, clearHistory, userLoadedRef, setCustomDsl, setCarbonLibrary,
    refreshSeriesCounts, loadedScenarioLabelRef, setScenarioCatalog,
  ]);
  refreshFromSessionRef.current = refreshStaticFromSession;

  return {
    resetForNewModel, presentCostBasisMigration, reloadSessionModel, refreshStaticFromSession,
  };
}

export type ModelLoad = ReturnType<typeof useModelLoad>;
