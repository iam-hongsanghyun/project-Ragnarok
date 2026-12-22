import { useCallback, useEffect, useState } from 'react';
import 'leaflet/dist/leaflet.css';
import 'react-calendar/dist/Calendar.css';
import { STORAGE_ERROR_EVENT, useFrontendPlugins } from 'features/core/extensions/frontendPlugins';
import { PluginsView } from 'features/core/extensions/PluginsView';
import { JournalView } from 'features/core/journal/JournalView';
import { clearSessionModel, DEFAULT_SESSION_ID, getSessionFullModel, putSessionModel, putStaticModel } from 'features/core/session/api/session';
import { clearSession, clearSessionModelOnly } from 'features/core/session/logic/sessionStore';
import { useModelLoad } from 'features/core/session/useModelLoad';
import { useOutsideChanges } from 'features/core/session/useOutsideChanges';
import { useSessionRestore } from 'features/core/session/useSessionRestore';
import { useWorkingModel } from 'features/core/session/useWorkingModel';
import { isAppLeaving, reloadPage } from 'features/core/settings/logic/reload';
import { SettingsView } from 'features/core/settings/SettingsView';
import { useSettings } from 'features/core/settings/useSettings';
import { forgeQueryApply, forgeQueryPreview } from 'features/model/forge/api/forge';
import { postSeasonalRating } from 'features/model/forge/api/seasonalRating';
import { postTemporalCluster, TemporalOptions, TemporalResult } from 'features/model/forge/api/temporal';
import { ForgeView } from 'features/model/forge/ForgeView';
import type { QueryEditRequest } from 'features/model/forge/logic/queryEdit';
import type { ClusterResult } from 'features/model/forge/logic/transforms';
import type { WorkbookFragment } from 'features/model/importers/api/databases';
import { DataView } from 'features/model/importers/DataView';
import { useImportedFragments } from 'features/model/importers/useImportedFragments';
import { MasterModelDialog } from 'features/model/master/MasterModelDialog';
import { useWorkingModelIssues } from 'features/model/model_check/useWorkingModelIssues';
import { CompositeEditModal } from 'features/model/plants/CompositeEditModal';
import { CompositesView } from 'features/model/plants/CompositesView';
import { useComposites } from 'features/model/plants/useComposites';
import { useProjectFiles } from 'features/model/project_file/useProjectFiles';
import { useWorkbookFile } from 'features/model/project_file/useWorkbookFile';
import { PypsaIoDialog } from 'features/model/pypsa_io/PypsaIoDialog';
import { usePypsaFiles } from 'features/model/pypsa_io/usePypsaFiles';
import { BuildView } from 'features/model/workbook/build/BuildView';
import { ModelView } from 'features/model/workbook/ModelView';
import { useModelFacts } from 'features/model/workbook/useModelFacts';
import { useSheetEdits } from 'features/model/workbook/useSheetEdits';
import { ControlPanelView } from 'features/modules/control_panel/ControlPanelView';
import { AnalyticsView } from 'features/results/AnalyticsView';
import { useShownRun } from 'features/results/useShownRun';
import { PhysicalRiskSubTab, PhysicalRiskView } from 'features/risk/physical_risk/PhysicalRiskView';
import type { SitingHandoff } from 'features/risk/screening/logic/screening';
import { ScreeningView } from 'features/risk/screening/ScreeningView';
import { SitingView } from 'features/risk/siting/SitingView';
import { ChainView } from 'features/run/chain/ChainView';
import { resampleOffset, workbookResolution } from 'features/run/options/logic/resolution';
import { normalizeRollingConfig } from 'features/run/options/logic/rolling';
import { normalizeSamplingConfig } from 'features/run/options/logic/sampling';
import { QueueView } from 'features/run/queue/QueueView';
import { RunDialog } from 'features/run/queue/RunDialog';
import { useRunQueue } from 'features/run/queue/useRunQueue';
import { useRunSubmit } from 'features/run/queue/useRunSubmit';
import { useConfigSheets } from 'features/run/scenarios/useConfigSheets';
import { useRunControls } from 'features/run/scenarios/useRunControls';
import { useScenarios } from 'features/run/scenarios/useScenarios';
import { HistoryView } from 'features/run/store/HistoryView';
import { useOpenRun } from 'features/run/store/useOpenRun';
import { useStoredRuns } from 'features/run/store/useStoredRuns';
import { ReportingView } from 'features/studies/reporting/ReportingView';
import { resumeTarget } from 'features/training/logic/catalog';
import { emptyProgress } from 'features/training/logic/progress';
import { SpotlightOverlay } from 'features/training/SpotlightOverlay';
import { hasNetwork } from 'features/training/tour/engine';
import { TourButton } from 'features/training/tour/TourButton';
import { TourHost } from 'features/training/tour/TourHost';
import { TrainingView } from 'features/training/TrainingView';
import { useTraining } from 'features/training/useTraining';
import { API_BASE, SHEETS } from 'lib/constants';
import { GridRow, WorkbookModel } from 'lib/types';
import { createEmptyWorkbook } from 'lib/workbook/workbook';
import { DialogProvider, useDialog } from 'shared/components/Dialog';
import { ViewPaneHeader } from 'shared/components/primitives';
import { ToastProvider, useToast } from 'shared/components/Toast';
import { usePersistedState } from 'shared/hooks/usePersistedState';
import { ErrorBoundary } from 'shell/ErrorBoundary';
import { AreaMenus, FileMenu, SingleViews } from 'shell/MenuBar';
import { RagnarokLogo } from 'shell/RagnarokLogo';
import { ExternalModuleHost } from 'shell/tabs/external/ExternalModuleHost';
import { useViews } from 'shell/useViews';
import { WelcomeView } from 'shell/WelcomeView';



function AppInner() {
  const { showToast } = useToast();
  const { confirm: confirmDialog } = useDialog();
  const [settings, updateSettings] = useSettings();
  const [status, setStatus] = useState('Ready. Open a workbook or import a project.');
  const [runDialogOpen, setRunDialogOpen] = useState(false);
  const views = useViews({ settings });
  const { tab, setTab, enabledModules, externalModules, activeExternalModule, viewGroups, handleSettingsNavigate } = views;
  const training = useTraining({ setTab, setRunDialogOpen });
  const {
    guide, setGuide, startGuide, completeGuide, trainingActiveId, setTrainingActiveId, trainingProgress, setTrainingProgress, trainingSection,
    setTrainingSection, activeTutorial, activeTutorialPosition,
  } = training;
  const workingModel = useWorkingModel({ settings, tab });
  const {
    model, setModel, requestStaticResync, modelPushesInFlight, sessionBootChecked, prepareModelForBackend, sessionSeriesCounts, refreshSeriesCounts,
    handleSessionSync,
  } = workingModel;
  const runControls = useRunControls({ settings, updateSettings });
  const {
    maxSnapshots, setMaxSnapshots, snapshotStart, setSnapshotStart, snapshotEnd, setSnapshotEnd, snapshotWeight, setSnapshotWeight, constraints,
    setConstraints, carbonPrice, setCarbonPrice, forceLp, setForceLp, dryRun, setDryRun, pathwayConfig, setPathwayConfig, rollingConfig,
    setRollingConfig, samplingConfig, setSamplingConfig, customDsl, setCustomDsl, stochasticConfig, setStochasticConfig, sclopfConfig,
    setSclopfConfig, reserveConfig, setReserveConfig, outageMcConfig, setOutageMcConfig, correlatedSamplingConfig, setCorrelatedSamplingConfig,
    rampConfig, setRampConfig, elccConfig, setElccConfig, convergenceConfig, setConvergenceConfig, lmpDecompositionConfig, setLmpDecompositionConfig,
    powerFlowConfig, setPowerFlowConfig, marketSimConfig, setMarketSimConfig, contingencyConfig, setContingencyConfig, mgaConfig, setMgaConfig,
    merchantConfig, setMerchantConfig, ownerColumn, setOwnerColumn, financeConfig, setFinanceConfig, bidStrategyConfig, setBidStrategyConfig,
    assetSwapConfig, setAssetSwapConfig, essConfig, setEssConfig, ppaConfig, setPpaConfig, demandResponseConfig, setDemandResponseConfig,
    carbonPriceSchedule, setCarbonPriceSchedule, carbonLibrary, setCarbonLibrary,
  } = runControls;
  const scenarios = useScenarios({ settings, runControls, setStatus });
  const {
    scenarioCatalog, setScenarioCatalog, activeScenario, scenarioDirty, filename, handleSelectScenario, handleDuplicateScenario,
    handleUpdateActiveScenarioFromCurrent, handleDeleteScenario, handleRenameScenario, handleScenarioNotesChange, handleAddScenarioFromConsole,
  } = scenarios;
  const shownRun = useShownRun({ settings, workingModel, runControls });
  const {
    analyticsSubTab, setAnalyticsSubTab, results, analyticsFocus, setAnalyticsFocus, chartSections, setChartSections, activeRunName,
    setActiveRunName, setNeededRunWindows, setNeededAssetKinds, validateResult, analyticsModel, analyticsBounds, analyticsBusIndex, selectedPeriod,
    periodStatus, displayResults, systemDispatchRows, systemDispatchSeries, storageRows,
  } = shownRun;
  const modelLoad = useModelLoad({ settings, workingModel, runControls, scenarios, shownRun });
  const { resetForNewModel, reloadSessionModel, refreshStaticFromSession } = modelLoad;
  const { settingsPendingReload, setSettingsPendingReload } = useOutsideChanges({ scenarios, modelLoad });
  useConfigSheets({ workingModel, runControls, scenarios });
  useSessionRestore({ workingModel, runControls, scenarios, modelLoad, setStatus });
  const { bounds, busIndex, carbonCheck, merchantOwners, modelCarriers, modelBuses } = useModelFacts({ workingModel, runControls });
  const { modelIssues } = useWorkingModelIssues({ workingModel });
  const { handleApplyImportedFragment, handleLoadStarterPack } = useImportedFragments({ workingModel, setStatus, setTab });
  const composites = useComposites({ workingModel, setStatus });
  const { compositeFocus, setCompositeFocus, compositePopup, setCompositePopup, handleApplyConversion, handleApplyPlantChange } = composites;
  const {
    updateRowValue, bulkPaste, addRow, deleteRow, reorderRow, addColumn, deleteColumn, renameColumn, clearSheet, handleImportTsSheet,
  } = useSheetEdits({ settings, workingModel, composites, views, setStatus });
  const storedRuns = useStoredRuns({ tab, shownRun, setStatus });
  const {
    backendRuns, refreshBackendRuns, convertingImports, runActivity, handleRenameBackendRun, handleDownloadBackendXlsx, handleExportBackendProject,
    handleDeleteBackendRuns,
  } = storedRuns;
  const openRun = useOpenRun({ settings, updateSettings, workingModel, runControls, scenarios, shownRun, modelLoad, storedRuns, setStatus, setTab });
  const { resultImportInputRef, handleOpenBackendRun, handleViewSelectedRuns, handleImportResultXlsx } = openRun;
  const runQueue = useRunQueue({ settings, updateSettings, workingModel, runControls, modelLoad, storedRuns, setTab });
  const {
    queueJobs, activeQueueJobs, queueConcurrency, queueCpuCount, refreshQueue, handleSetQueueConcurrency, handleCancelQueueItem,
    handleRerunQueueItem, handleDeleteQueueItem, handleImportQueueItem,
  } = runQueue;
  const runSubmit = useRunSubmit({ settings, workingModel, runControls, scenarios, shownRun, runQueue, setStatus, setRunDialogOpen });
  const { buildExportBody, batchBusy, handleRunBatch, handleRunModel, exportLpBusy, handleExportLp } = runSubmit;
  const {
    setFileHandle, fileInputRef, handleImport, handleOpenWorkbook, saveWorkbook, saveAsWorkbook,
  } = useWorkbookFile({ settings, workingModel, scenarios, modelLoad, runSubmit, setStatus });
  const {
    projectImportInputRef, handleImportProject, handleExportProjectFile, handleExportProject, handleStartFromScratch, handleLoadExample,
    handleMasterDerived,
  } = useProjectFiles({
    settings, workingModel, runControls, scenarios, shownRun, modelLoad, storedRuns, openRun, runSubmit, setStatus, setTab,
  });
  const {
    pypsaIoOpen, setPypsaIoOpen, csvFolderImportInputRef, netcdfImportInputRef, hdf5ImportInputRef, handlePypsaIoImported, handlePypsaIoExport,
    handleExportNetcdf, handleExportHdf5, handleImportNetcdf, handleImportHdf5, handleExportCsvFolder, handleImportCsvFolder,
  } = usePypsaFiles({ settings, workingModel, runControls, scenarios, shownRun, modelLoad, storedRuns, openRun, setStatus, setTab });

  const [physicalRiskSubTab, setPhysicalRiskSubTab] = usePersistedState<PhysicalRiskSubTab>('ui:physical-risk-subtab', 'Assets');
  // History top-tab sub-navigation: the live run Queue, or the persisted run History.
  const [historySubTab, setHistorySubTab] = usePersistedState<'Queue' | 'History' | 'Edits'>('ui:history-subtab', 'History');
  // Master-model dialog (Model toolbar → Master…): import a multi-year master
  // and derive a filtered working model from it.
  const [masterDialogOpen, setMasterDialogOpen] = useState(false);
  const [jumpTo, setJumpTo] = useState<{ sheet: string; rowIndex: number } | null>(null);

  const frontendPlugins = useFrontendPlugins();
  // A plugin / config write the browser refused (quota) must reach the user.
  useEffect(() => {
    const onStorageError = (event: Event) => {
      const detail = (event as CustomEvent<string>).detail;
      showToast(typeof detail === 'string' ? detail : 'Browser storage refused a write.', 'error');
    };
    window.addEventListener(STORAGE_ERROR_EVENT, onStorageError);
    return () => window.removeEventListener(STORAGE_ERROR_EVENT, onStorageError);
  }, [showToast]);

  // Forge → network clustering. Sync the working model to the session (same as a
  // run — the browser holds only static sheets, the backend keeps the series),
  // then ask the backend to reduce it. Returns the reduced model for preview.
  const handleClusterPreview = useCallback(
    async (opts: {
      nClusters: number;
      method: string;
      resolveConflicts: boolean;
      conflictStrategy: string;
      groupByColumn?: string;
      aggregateComponents?: string[];
      hacFeatures?: string[];
      hacAffinity?: string;
      hacLinkage?: string;
    }): Promise<ClusterResult> => {
      await putStaticModel(prepareModelForBackend(model));
      const resp = await fetch(`${API_BASE}/api/transform/cluster`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          sessionId: DEFAULT_SESSION_ID,
          nClusters: opts.nClusters,
          method: opts.method,
          resolveConflicts: opts.resolveConflicts,
          conflictStrategy: opts.conflictStrategy,
          groupByColumn: opts.groupByColumn ?? null,
          aggregateComponents: opts.aggregateComponents ?? [],
          ...(opts.method === 'hac' ? { hacFeatures: opts.hacFeatures, hacAffinity: opts.hacAffinity, hacLinkage: opts.hacLinkage } : {}),
        }),
      });
      if (!resp.ok) {
        throw new Error((await resp.text()) || `Clustering failed (HTTP ${resp.status})`);
      }
      return (await resp.json()) as ClusterResult;
    },
    [model, prepareModelForBackend],
  );

  // Apply a previewed clustering: the reduced topology becomes the new working
  // model (it's a different network, so a full replace, not a sheet merge).
  const handleClusterApply = useCallback(
    (clustered: WorkbookModel) => {
      resetForNewModel(clustered);
      setActiveRunName(null);
      showToast('Network reduced — clustered model loaded into the editor', 'success');
    },
    [resetForNewModel, showToast, setActiveRunName],
  );

  // Forge → temporal clustering (P35). Same flow as network clustering: sync the
  // working model to the session, reduce it there, preview, then replace on apply.
  const handleTemporalPreview = useCallback(
    async (opts: TemporalOptions): Promise<TemporalResult> => {
      await putStaticModel(prepareModelForBackend(model));
      return postTemporalCluster(opts);
    },
    [model, prepareModelForBackend],
  );

  const handleTemporalApply = useCallback(
    (reduced: WorkbookModel) => {
      resetForNewModel(reduced);
      setActiveRunName(null);
      showToast('Time axis reduced — clustered model loaded into the editor', 'success');
    },
    [resetForNewModel, showToast, setActiveRunName],
  );

  // Forge → set a carrier's total capacity to a target. Sync the working model
  // to the session (same as a run), ask the backend to redistribute the target
  // across the carrier's generators, then replace the working model with the
  // returned one.
  const handleScaleCarrierCapacity = useCallback(
    async (opts: {
      carrier: string;
      targetMw: number;
      method: 'proportional' | 'equal' | 'custom';
      mode: 'cap' | 'fix';
      shares?: Record<string, number>;
    }) => {
      await putStaticModel(prepareModelForBackend(model));
      const resp = await fetch(`${API_BASE}/api/transform/scale-carrier-capacity`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          sessionId: DEFAULT_SESSION_ID,
          carrier: opts.carrier,
          targetMw: opts.targetMw,
          method: opts.method,
          mode: opts.mode,
          shares: opts.shares ?? null,
        }),
      });
      if (!resp.ok) {
        throw new Error((await resp.text()) || `Capacity adjustment failed (HTTP ${resp.status})`);
      }
      const result = await resp.json();
      resetForNewModel(result.model as WorkbookModel);
      setActiveRunName(null);
      showToast(`Carrier capacity updated — ${opts.carrier} set to ${opts.targetMw} MW`, 'success');
      return result;
    },
    [model, prepareModelForBackend, resetForNewModel, showToast, setActiveRunName],
  );

  // Forge → Query & edit. Sync the browser's static edits to the session first
  // (server-side joins/filters read the full model there), then run the query.
  const handleQueryEditPreview = useCallback(
    async (req: QueryEditRequest) => {
      await putStaticModel(prepareModelForBackend(model));
      return forgeQueryPreview(req);
    },
    [model, prepareModelForBackend],
  );
  const handleQueryEditApply = useCallback(
    async (req: QueryEditRequest) => {
      await putStaticModel(prepareModelForBackend(model));
      const result = await forgeQueryApply(req);
      // The edit is written SERVER-SIDE (patch_sheet / transform_series), so
      // reload the model FROM the session — never push the stale browser model
      // back (that would clobber the edit). reloadSessionModel also relearns the
      // series counts for the temporal path.
      await reloadSessionModel();
      return result;
    },
    [model, prepareModelForBackend, reloadSessionModel],
  );

  // Forge → T1(a) snapshot-window retarget. Sync static edits, retarget on the
  // server (regenerates snapshots + reindexes all temporal sheets), then reload.
  const handleRetargetSnapshots = useCallback(
    async (opts: { start: string; end: string; stepHours: number; fill: string }) => {
      await putStaticModel(prepareModelForBackend(model));
      const resp = await fetch(`${API_BASE}/api/session/snapshots/retarget`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ sessionId: DEFAULT_SESSION_ID, ...opts }),
      });
      if (!resp.ok) throw new Error((await resp.text()) || `Retarget failed (HTTP ${resp.status})`);
      const data = await resp.json();
      await reloadSessionModel();
      showToast(`Snapshots retargeted to ${data.snapshots} steps`, 'success');
      return data as { snapshots: number; retargeted: string[] };
    },
    [model, prepareModelForBackend, reloadSessionModel, showToast],
  );

  // Forge → T1(b) multi-year forecast (grow demand + re-date to a future year).
  const handleForecastSnapshots = useCallback(
    async (opts: { fromYear: number; toYear: number; growthPct: number; method: string }) => {
      await putStaticModel(prepareModelForBackend(model));
      const resp = await fetch(`${API_BASE}/api/session/snapshots/forecast`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ sessionId: DEFAULT_SESSION_ID, ...opts }),
      });
      if (!resp.ok) throw new Error((await resp.text()) || `Forecast failed (HTTP ${resp.status})`);
      const data = await resp.json();
      await reloadSessionModel();
      showToast(`Projected to ${opts.toYear} (demand ×${data.growthFactor})`, 'success');
      return data as { toYear: number; growthFactor: number; grown: string[]; note?: string };
    },
    [model, prepareModelForBackend, reloadSessionModel, showToast],
  );

  // Forge → I3 driver-based demand forecast (evolve the demand SHAPE from
  // population/GDP/electrification drivers, not just its level).
  const handleDriverForecast = useCallback(
    async (opts: {
      fromYear: number; toYear: number; popGrowthPct: number; gdpGrowthPct: number;
      gdpElasticity: number; heatAddedGWh: number; evAddedGWh: number;
    }) => {
      await putStaticModel(prepareModelForBackend(model));
      const resp = await fetch(`${API_BASE}/api/session/snapshots/driver-forecast`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ sessionId: DEFAULT_SESSION_ID, snapshotWeight, ...opts }),
      });
      if (!resp.ok) throw new Error((await resp.text()) || `Driver forecast failed (HTTP ${resp.status})`);
      const data = await resp.json();
      await reloadSessionModel();
      showToast(`Demand evolved to ${opts.toYear} (macro ×${data.macroFactor})`, 'success');
      return data as { snapshots: number; macroFactor: number; heatAddedMwh: number; evAddedMwh: number };
    },
    [model, prepareModelForBackend, reloadSessionModel, showToast, snapshotWeight],
  );

  // Forge → M4 EV-fleet demand reshaping (home overnight / work daytime).
  const handleEvDemand = useCallback(
    async (opts: { fleetSize: number; kwhPerVehicleDay: number; homeChargingShare: number }) => {
      await putStaticModel(prepareModelForBackend(model));
      const resp = await fetch(`${API_BASE}/api/session/snapshots/ev-demand`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ sessionId: DEFAULT_SESSION_ID, snapshotWeight, ...opts }),
      });
      if (!resp.ok) throw new Error((await resp.text()) || `EV demand failed (HTTP ${resp.status})`);
      const data = await resp.json();
      await reloadSessionModel();
      showToast(`EV fleet added ${Math.round(data.addedMwh).toLocaleString()} MWh of charging load`, 'success');
      return data as { rows: number; addedMwh: number; homeMwh: number; workMwh: number };
    },
    [model, prepareModelForBackend, reloadSessionModel, showToast, snapshotWeight],
  );

  // Run dialog / Settings → Window "resolution": a VISIBLE transform of the workbook, not a run-time stride. It calls the
  // same temporal resample as Forge → Temporal, which writes the reduced snapshots, the weightings and the block-mean
  // series into the working model (the user sees them in the sheets).
  const handleApplyResolution = useCallback(
    async (hours: number) => {
      const current = workbookResolution(model.snapshots);
      if (current.mismatch) {
        showToast(`The timestamps are ${current.spacingHours}h apart but the weighting is ${current.weightingHours}h: set the weightings from the timestamp spacing first.`, 'error');
        return;
      }
      if (hours === current.weightingHours) return;
      if (hours < current.weightingHours) {
        showToast(`The workbook is already at ${current.weightingHours}h; resampling can only coarsen it. Rebuild or reload the finer data first.`, 'error');
        return;
      }
      try {
        await putStaticModel(prepareModelForBackend(model));
        const reduced = await postTemporalCluster({ method: 'resample', offset: resampleOffset(hours) });
        resetForNewModel(reduced.model);
        setActiveRunName(null);
        showToast(`Resampled to ${hours}h: ${reduced.before.snapshots} → ${reduced.after.snapshots} snapshots, weights ${hours}h written into the workbook`, 'success');
      } catch (e) {
        showToast(e instanceof Error ? e.message : 'Resample failed', 'error');
      }
    },
    [model, prepareModelForBackend, resetForNewModel, showToast, setActiveRunName],
  );

  // Visible action: fill objective / stores / generators of the snapshots sheet from the timestamp spacing.
  const handleSetWeightingsFromSpacing = useCallback(
    async () => {
      try {
        await putStaticModel(prepareModelForBackend(model));
        const resp = await fetch(`${API_BASE}/api/model/set-weightings-from-spacing`, {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ sessionId: DEFAULT_SESSION_ID }),
        });
        if (!resp.ok) throw new Error(((await resp.json().catch(() => ({}))) as { detail?: string }).detail || `Set weightings failed (HTTP ${resp.status})`);
        const report = await resp.json() as { changed: number; rows: number; medianSpacingHours: number | null };
        await reloadSessionModel();
        showToast(`Snapshot weightings set from the timestamps: ${report.changed} of ${report.rows} rows changed (median ${report.medianSpacingHours ?? '?'}h)`, 'success');
      } catch (e) {
        showToast(e instanceof Error ? e.message : 'Set weightings failed', 'error');
      }
    },
    [model, prepareModelForBackend, reloadSessionModel, showToast],
  );

  // Screening -> Siting: the ticked sites become the Siting tab's candidate region and shortlist. Nothing in the model changes.
  const [sitingHandoff, setSitingHandoff] = useState<SitingHandoff | null>(null);
  const handleOpenInSiting = useCallback((handoff: SitingHandoff) => {
    setSitingHandoff(handoff);
    setTab('Siting');
  }, [setTab]);

  // Rolling horizon refuses cyclic storage; this visible step writes the flags (cyclic_state_of_charge / e_cyclic = false).
  const handleMakeNonCyclic = useCallback(
    async () => {
      try {
        await putStaticModel(prepareModelForBackend(model));
        const resp = await fetch(`${API_BASE}/api/model/make-noncyclic`, {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ sessionId: DEFAULT_SESSION_ID }),
        });
        if (!resp.ok) throw new Error(((await resp.json().catch(() => ({}))) as { detail?: string }).detail || `Make non-cyclic failed (HTTP ${resp.status})`);
        const out = await resp.json() as { changed: unknown[] };
        await reloadSessionModel();
        showToast(out.changed.length ? `${out.changed.length} cyclic storage flag(s) set to false` : 'No cyclic storage in the model', 'success');
      } catch (e) {
        showToast(e instanceof Error ? e.message : 'Make non-cyclic failed', 'error');
      }
    },
    [model, prepareModelForBackend, reloadSessionModel, showToast],
  );

  // Guard against accidental session loss on browser back / forward / refresh /
  // close. The workbook lives only in memory and there is no client-side
  // router, so a stray back-swipe (the macOS trackpad gesture) unloads the app
  // and resets it to the empty Welcome state, orphaning any running solve.
  // While a run is in progress OR a model is loaded, ask the browser to confirm
  // before unloading: clicking "Stay" cancels the navigation and keeps the
  // model and the solve intact. The dialog is browser-native (its wording is
  // fixed by the browser) and only armed when there is work to protect, so the
  // empty Welcome screen never prompts.
  useEffect(() => {
    const hasWork =
      queueJobs.length > 0 || SHEETS.some((sheet) => (model[sheet]?.length ?? 0) > 0);
    if (!hasWork) return undefined;
    const onBeforeUnload = (e: BeforeUnloadEvent) => {
      if (isAppLeaving()) return; // the app's own reload or move never waits on a person
      e.preventDefault();
      e.returnValue = ''; // Chrome/Edge require returnValue to be set to prompt.
    };
    window.addEventListener('beforeunload', onBeforeUnload);
    return () => window.removeEventListener('beforeunload', onBeforeUnload);
  }, [queueJobs.length, model]);

  // Forge session-side transforms (slice, merge, written sample) return a whole model: a full replace, like clustering.
  const handleReplaceModel = useCallback(
    (next: WorkbookModel, message: string) => {
      resetForNewModel(next);
      setActiveRunName(null);
      showToast(message, 'success');
    },
    [resetForNewModel, showToast, setActiveRunName],
  );

  // Forge → attach Open-Meteo renewable profiles to the existing fleet by
  // coordinate. Sync static sheets first (the backend resolves each generator's
  // x/y from the session model), call the transform, and merge the returned
  // generators-p_max_pu via the same fragment path the importers use.
  // Forge → I4 hydro inflow: GloFAS discharge-shaped storage_units-inflow.
  const handleAttachHydroInflow = useCallback(
    async (opts: { dateFrom: string; dateTo: string; targetCapacityFactor: number; utcOffset: number; hydroCarriers?: string[] }) => {
      await putStaticModel(prepareModelForBackend(model));
      const resp = await fetch(`${API_BASE}/api/transform/hydro-inflow`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ sessionId: DEFAULT_SESSION_ID, ...opts }),
      });
      if (!resp.ok) throw new Error((await resp.text()) || `Hydro inflow failed (HTTP ${resp.status})`);
      const data = await resp.json();
      handleApplyImportedFragment(
        { sheets: data.sheets ?? {}, snapshots: data.snapshots ?? undefined } as WorkbookFragment,
        'Hydro inflow (GloFAS)', 'working model',
      );
      return data as { attached: string[]; skipped: string[]; sites: number; notes: string[] };
    },
    [model, prepareModelForBackend, handleApplyImportedFragment],
  );

  // Forge → seasonal line ratings (PyPSA Lines.apply_seasonal_rating). The backend
  // returns the model with `lines-s_max_pu` written; only that series sheet is merged
  // back so the editor keeps its own edits (s_nom is untouched).
  const handleApplySeasonalRating = useCallback(
    async (opts: { ratings: Record<string, { summer: number; winter: number }>; summerMonths: number[]; compose: boolean }) => {
      await putStaticModel(prepareModelForBackend(model));
      const data = await postSeasonalRating(opts.ratings, opts.summerMonths, opts.compose);
      handleApplyImportedFragment(
        { sheets: { 'lines-s_max_pu': data.model['lines-s_max_pu'] ?? [] } } as WorkbookFragment,
        'Seasonal line ratings', 'working model',
      );
      return { lines: data.lines, summerMonths: data.summerMonths, compose: data.compose, snapshots: data.snapshots };
    },
    [model, prepareModelForBackend, handleApplyImportedFragment],
  );

  const handleAttachRenewableProfiles = useCallback(
    async (opts: { dateFrom: string; dateTo: string; performanceRatio: number; source: string; utcOffset?: number; solarCarriers?: string[]; windCarriers?: string[] }) => {
      await putStaticModel(prepareModelForBackend(model));
      const resp = await fetch(`${API_BASE}/api/transform/renewable-profiles`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          sessionId: DEFAULT_SESSION_ID,
          dateFrom: opts.dateFrom,
          dateTo: opts.dateTo,
          performanceRatio: opts.performanceRatio,
          source: opts.source,
          utcOffset: opts.utcOffset ?? 0,
          solarCarriers: opts.solarCarriers ?? null,
          windCarriers: opts.windCarriers ?? null,
        }),
      });
      if (!resp.ok) {
        throw new Error((await resp.text()) || `Attaching profiles failed (HTTP ${resp.status})`);
      }
      const data = await resp.json();
      handleApplyImportedFragment(
        { sheets: data.sheets ?? {}, snapshots: data.snapshots ?? undefined } as WorkbookFragment,
        'Open-Meteo renewable profiles',
        'the existing fleet',
      );
      return {
        attached: (data.attached ?? []) as string[],
        skipped: (data.skipped ?? []) as string[],
        sites: (data.sites ?? 0) as number,
      };
    },
    [model, prepareModelForBackend, handleApplyImportedFragment],
  );

  // File menu: Clear drops the model, Clear cache also wipes every saved preference and reloads.
  const handleClearModel = async () => {
    if (!(await confirmDialog(
      'This removes the loaded model, every unsaved edit, and the current '
      + 'results — on both the frontend and the backend session.\n\n'
      + 'Your settings, run controls, history, and installed plugins are KEPT. '
      + '(Use "Clear cache" to also wipe settings and reload.)',
      { title: 'Clear the model?', confirmText: 'Clear model', danger: true },
    ))) return;
    // Clear the MODEL only: reset the frontend workbook + results, drop
    // the backend session model, and remove just the persisted model
    // record (controls/settings/prefs survive). No reload.
    resetForNewModel(createEmptyWorkbook(), 'untitled.xlsx');
    setFileHandle(null);
    void clearSessionModel();
    await clearSessionModelOnly();
    setStatus('Model cleared. Settings kept.');
  };
  const handleClearCache = async () => {
    if (!(await confirmDialog(
      'This removes:\n'
      + '  • the loaded model + every unsaved edit + every result\n'
      + '  • every persisted UI preference (column widths, panel sizes,\n'
      + '    Data-view selection, settings, run history, recent files)\n\n'
      + 'Installed plugins are KEPT (uninstall them from the Plugins tab).\n\n'
      + 'Ragnarok will reload to the Welcome page.',
      { title: 'Clear the cache?', confirmText: 'Clear cache', danger: true },
    ))) return;
    // Wipe Ragnarok-owned cache / preference keys (`pypsa.*`,
    // `ragnarok:*`, `ui:*`). Installed plugins are USER-OWNED
    // CONTENT, not cache — Clear must NOT uninstall them (same
    // PRESERVE rule as the build-id wipe in index.tsx). Plugin
    // keys live under `ragnarok:fe-plugins:`.
    try {
      const PRESERVE = ['ragnarok:fe-plugins:'];
      const doomed: string[] = [];
      for (let i = 0; i < window.localStorage.length; i += 1) {
        const key = window.localStorage.key(i);
        if (!key) continue;
        if (PRESERVE.some((p) => key.startsWith(p))) continue;
        if (
          key.startsWith('pypsa.')
          || key.startsWith('ragnarok:')
          || key.startsWith('ui:')
        ) {
          doomed.push(key);
        }
      }
      for (const key of doomed) window.localStorage.removeItem(key);
    } catch {
      /* storage unavailable */
    }
    resetForNewModel(createEmptyWorkbook(), 'untitled.xlsx');
    setFileHandle(null);
    // Drop the backend session model too (fire-and-forget; the reload
    // below doesn't depend on it).
    void clearSessionModel();
    // Wipe the persisted IndexedDB session too, and await it so the
    // delete commits before the reload (otherwise it would restore).
    await clearSession();
    // Reload so every component re-reads its now-empty persisted
    // state and the Welcome view is restored as the landing page.
    reloadPage();
  };

  return (
    <div className="studio-shell">
      {settingsPendingReload && (
        <div className="settings-reload-banner" role="status">
          <span>An agent changed this project’s settings.</span>
          <button type="button" className="tb-btn" onClick={reloadPage}>Reload to apply</button>
          <button type="button" className="tb-btn tb-btn--muted" onClick={() => setSettingsPendingReload(false)}>Later</button>
        </div>
      )}
      <input ref={fileInputRef} type="file" accept=".xlsx,.xls,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet,application/vnd.ms-excel" hidden onChange={handleImport} />
      <input ref={projectImportInputRef} type="file" accept=".db,.sqlite,.sqlite3,.zip,application/zip,.xlsx,.xls,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet,application/vnd.ms-excel" hidden onChange={handleImportProject} />
      <input ref={resultImportInputRef} type="file" accept=".zip,application/zip,.xlsx,.xls,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet,application/vnd.ms-excel" hidden multiple onChange={handleImportResultXlsx} />
      <input ref={csvFolderImportInputRef} type="file" accept=".zip,application/zip" hidden onChange={handleImportCsvFolder} />
      <input ref={netcdfImportInputRef} type="file" accept=".nc" hidden onChange={handleImportNetcdf} />
      <input ref={hdf5ImportInputRef} type="file" accept=".h5,.hdf5" hidden onChange={handleImportHdf5} />

      {/* ── Top bar ──
        Layout: [Brand] [areas]   …spacer…   [queue] [tutorial] [file] <status> [Training] [Plugins] [Settings] [Run]
        The menus of the areas are the only way to switch views. Clear and Clear cache sit in the file menu;
        the other file operations live in the Model view's toolbar. */}
      <header className="topbar">
        <div className="topbar-left">
          <button
            type="button"
            className="topbar-brand topbar-brand--button"
            onClick={() => setTab('Welcome')}
            title="Go to Welcome page"
            aria-label="Go to Welcome page"
          >
            <RagnarokLogo size={18} title="" className="topbar-brand-mark" />
            <span className="topbar-brand-name">Ragnarok</span>
          </button>
          <AreaMenus
            areas={viewGroups.areas}
            tab={tab}
            onTabChange={setTab}
            validateResult={validateResult}
            pluginCount={frontendPlugins.installed.length}
          />
        </div>
        <div className="topbar-right">
          {activeQueueJobs.length > 0 && (
            <button
              className="tb-btn topbar-queue"
              onClick={() => { setTab('History'); setHistorySubTab('Queue'); }}
              title="Open the run queue"
            >
              <span className="topbar-spinner" />
              {activeQueueJobs.some((j) => j.status === 'running') ? 'Running' : 'Queued'} ({activeQueueJobs.length})
            </button>
          )}
          {/* Resume the open tutorial. A learner leaves Training to do the work
              and would otherwise have no way back to the step they were on. */}
          {activeTutorial && tab !== 'Training' && (
            <button
              type="button"
              className="topbar-training"
              onClick={() => {
                // "Back to tutorial" means back to WHERE THE LEARNER WAS: the
                // module and step they were on, not the Training front page. If a
                // walkthrough was closed mid-way on that step, resume it at that
                // stage — the overlay itself navigates to the right view.
                const target = resumeTarget(activeTutorial, trainingProgress[activeTutorial.id] ?? emptyProgress());
                setTrainingSection(target.section);
                if (guide) { setGuide(null); setTab('Training'); return; }
                const step = activeTutorial.steps.find((s) => s.id === target.stepId);
                if (step?.spotlights && target.guideStop > 0) {
                  startGuide(step.spotlights, step.id, target.guideStop);
                } else {
                  setTab('Training');
                }
              }}
              title={`Back to "${activeTutorial.title}"`}
            >
              Back to tutorial
              {activeTutorialPosition && (
                <span className="topbar-training__step">
                  {activeTutorialPosition.index + 1}/{activeTutorialPosition.count}
                </span>
              )}
            </button>
          )}
          <TourButton />
          <FileMenu
            filename={filename}
            entries={[
              { id: 'clear', label: 'Clear', hint: 'Remove the loaded model (frontend + backend), keep settings', onSelect: () => void handleClearModel() },
              { id: 'clear-cache', label: 'Clear cache', hint: 'Remove the loaded model AND wipe every persisted UI preference', onSelect: () => void handleClearCache() },
            ]}
          />
          {/* runMeta is absent on reconstructed bundles (imported projects /
              light restored runs) — an unguarded read here crashed the whole
              app at boot when such a run was the restored one. */}
          {displayResults?.runMeta && (
            <span className="topbar-run-meta">{displayResults.runMeta.snapshotCount} snaps · {Number((displayResults.runMeta.snapshotWeight ?? 1).toFixed(2))}h</span>
          )}
          <span className="topbar-status" title={status}>{status}</span>
          <SingleViews
            views={viewGroups.single}
            tab={tab}
            onTabChange={setTab}
            validateResult={validateResult}
            pluginCount={frontendPlugins.installed.length}
          />
          <button
            className="run-button"
            data-tour="run-button"
            onClick={() => setRunDialogOpen(true)}
            disabled={modelPushesInFlight > 0}
            title={modelPushesInFlight > 0
              ? 'Sending the model to the backend - Run is available when that finishes'
              : 'Queue a run (runs execute one at a time)'}
          >
            Run
          </button>
        </div>
      </header>

      <div className="workspace-body">
        <div className="workspace-main">

          {/* ── Settings tab ── */}
          {(tab === 'Settings' || tab === 'Market' || (tab === 'PostAnalysis' && enabledModules.has('PostAnalysis'))) && (
            <SettingsView
              key={tab === 'Market' ? 'market' : tab === 'PostAnalysis' ? 'analysis' : 'settings'}
              variant={tab === 'Market' ? 'market' : tab === 'PostAnalysis' ? 'analysis' : 'settings'}
              onNavigateExternal={handleSettingsNavigate}
              model={model}
              priceSeries={results?.systemPriceSeries ?? null}
              loadShape={results?.dispatchSeries?.map((p) => p.total ?? 0) ?? null}
              scenarioCatalog={scenarioCatalog}
              activeScenarioLabel={activeScenario?.label ?? null}
              scenarioDirty={scenarioDirty}
              onSelectScenario={handleSelectScenario}
              onCreateScenarioFromCurrent={() => void handleAddScenarioFromConsole()}
              onDuplicateScenario={handleDuplicateScenario}
              onUpdateActiveScenarioFromCurrent={handleUpdateActiveScenarioFromCurrent}
              onDeleteScenario={handleDeleteScenario}
              onRenameScenario={handleRenameScenario}
              onScenarioNotesChange={handleScenarioNotesChange}
              maxConcurrency={queueCpuCount}
              batchBusy={batchBusy}
              onScenarioCatalogChange={setScenarioCatalog}
              onRunBatch={handleRunBatch}
              onGoToComparison={() => { setTab('Analytics'); setAnalyticsSubTab('Comparison'); }}
              pathwayConfig={pathwayConfig}
              onPathwayConfigChange={setPathwayConfig}
              rollingConfig={rollingConfig}
              onRollingConfigChange={(config) => setRollingConfig(normalizeRollingConfig(config))}
              samplingConfig={samplingConfig}
              onSamplingConfigChange={(config) => setSamplingConfig(normalizeSamplingConfig(config))}
              stochasticConfig={stochasticConfig}
              onStochasticConfigChange={setStochasticConfig}
              sclopfConfig={sclopfConfig}
              onSclopfConfigChange={setSclopfConfig}
              reserveConfig={reserveConfig}
              onReserveConfigChange={setReserveConfig}
              outageMcConfig={outageMcConfig}
              onOutageMcConfigChange={setOutageMcConfig}
              correlatedSamplingConfig={correlatedSamplingConfig}
              onCorrelatedSamplingConfigChange={setCorrelatedSamplingConfig}
              rampConfig={rampConfig}
              onRampConfigChange={setRampConfig}
              elccConfig={elccConfig}
              onElccConfigChange={setElccConfig}
              convergenceConfig={convergenceConfig}
              onConvergenceConfigChange={setConvergenceConfig}
              lmpDecompositionConfig={lmpDecompositionConfig}
              onLmpDecompositionConfigChange={setLmpDecompositionConfig}
              powerFlowConfig={powerFlowConfig}
              onPowerFlowConfigChange={setPowerFlowConfig}
              marketSimConfig={marketSimConfig}
              onMarketSimConfigChange={setMarketSimConfig}
              contingencyConfig={contingencyConfig}
              onContingencyConfigChange={setContingencyConfig}
              mgaConfig={mgaConfig}
              onMgaConfigChange={setMgaConfig}
              merchantConfig={merchantConfig}
              onMerchantConfigChange={setMerchantConfig}
              bidStrategyConfig={bidStrategyConfig}
              onBidStrategyConfigChange={setBidStrategyConfig}
              assetSwapConfig={assetSwapConfig}
              onAssetSwapConfigChange={setAssetSwapConfig}
              essConfig={essConfig}
              onEssConfigChange={setEssConfig}
              ppaConfig={ppaConfig}
              onPpaConfigChange={setPpaConfig}
              demandResponseConfig={demandResponseConfig}
              onDemandResponseConfigChange={setDemandResponseConfig}
              modelCarriers={modelCarriers}
              modelBuses={modelBuses}
              merchantOwners={merchantOwners}
              ownerColumn={ownerColumn}
              onOwnerColumnChange={setOwnerColumn}
              financeConfig={financeConfig}
              onFinanceConfigChange={setFinanceConfig}
              maxSnapshots={maxSnapshots}
              snapshotStart={snapshotStart}
              snapshotEnd={snapshotEnd}
              snapshotWeight={snapshotWeight}
              onSnapshotStartChange={setSnapshotStart}
              onSnapshotEndChange={setSnapshotEnd}
              onSnapshotWeightChange={setSnapshotWeight}
              onApplyResolution={handleApplyResolution}
              onSetWeightingsFromSpacing={handleSetWeightingsFromSpacing}
              onMakeNonCyclic={handleMakeNonCyclic}
              onSessionSync={handleSessionSync}
              onSessionReload={reloadSessionModel}
              carbonPrice={carbonPrice}
              onCarbonPriceChange={setCarbonPrice}
              carbonPriceSchedule={carbonPriceSchedule}
              onCarbonPriceScheduleChange={setCarbonPriceSchedule}
              carbonLibrary={carbonLibrary}
              onCarbonLibraryChange={setCarbonLibrary}
              carbonCheck={carbonCheck}
              constraints={constraints}
              onConstraintsChange={setConstraints}
              customDsl={customDsl}
              onCustomDslChange={setCustomDsl}
              appliedConstraints={displayResults?.appliedConstraints}
              onUpdateRow={updateRowValue}
              onAddRow={addRow}
              onDeleteRow={deleteRow}
              dateFormat={settings.dateFormat}
              onDateFormatChange={(f) => updateSettings({ dateFormat: f })}
              currencyCode={settings.currencyCode}
              currencySymbol={settings.currencySymbol}
              onCurrencyChange={(code, symbol) => updateSettings({ currencyCode: code, currencySymbol: symbol })}
              discountRate={settings.discountRate}
              onDiscountRateChange={(v) => updateSettings({ discountRate: v })}
              onWorkbookChanged={() => { void refreshStaticFromSession(); }}
              enableLoadShedding={settings.enableLoadShedding}
              onEnableLoadSheddingChange={(v) => updateSettings({ enableLoadShedding: v })}
              loadSheddingCost={settings.loadSheddingCost}
              onLoadSheddingCostChange={(v) => updateSettings({ loadSheddingCost: v })}
              solverThreads={settings.solverThreads}
              solverType={settings.solverType}
              solveAcceptance={settings.solveAcceptance}
              objectiveAutoScale={settings.objectiveAutoScale}
              backend={settings.backend}
              onBackendChange={(v) => updateSettings({ backend: v })}
              advancedSolve={settings.advancedSolve}
              onAdvancedSolveChange={(v) => updateSettings({ advancedSolve: v })}
              limits={settings.limits}
              onLimitsChange={(v) => updateSettings({ limits: v })}
              queuePollSeconds={settings.queuePollSeconds}
              onSolverThreadsChange={(v) => updateSettings({ solverThreads: v })}
              onSolverTypeChange={(v) => updateSettings({ solverType: v })}
              onSolveAcceptanceChange={(v) => updateSettings({ solveAcceptance: v })}
              onObjectiveAutoScaleChange={(v) => updateSettings({ objectiveAutoScale: v })}
              onQueuePollSecondsChange={(v) => updateSettings({ queuePollSeconds: v })}
              enabledModules={settings.enabledModules}
              onEnabledModulesChange={(csv) => updateSettings({ enabledModules: csv })}
              externalModules={externalModules}
              onCarrierColorChange={(rowIndex, color) => updateRowValue('carriers', rowIndex, 'color', color)}
              onCarrierReorder={(fromIndex, toIndex) => reorderRow('carriers', fromIndex, toIndex)}
              lineCount={model.lines.length}
              transformerCount={model.transformers.length}
            />
          )}

          {tab === 'Build' && (
            <BuildView
              model={model}
              busIndex={busIndex}
              onUpdateRow={updateRowValue}
              onAddRow={addRow}
              onDeleteRow={deleteRow}
              onAddColumn={addColumn}
              onDeleteColumn={deleteColumn}
              onRenameColumn={renameColumn}
              onClearTable={clearSheet}
              onImportTsSheet={handleImportTsSheet}
              onBulkPaste={bulkPaste}
              modelIssues={modelIssues}
              currencySymbol={settings.currencySymbol}
              dateFormat={settings.dateFormat}
              onOpenRunSetup={() => { setDryRun(false); setRunDialogOpen(true); }}
              onOpenConstraintsWorkspace={() => handleSettingsNavigate('constraints')}
              onSessionSync={handleSessionSync}
              onApplyConversion={handleApplyConversion}
              onOpenComposites={(plantId) => { setCompositeFocus(plantId ?? null); setTab('Composites'); }}
              hasComposites={enabledModules.has('Composites')}
              discountRate={settings.discountRate}
              requestedStep={guide?.stops[guide.index]?.buildStep ?? null}
              snapshotWeight={snapshotWeight}
              onSnapshotWeightChange={setSnapshotWeight}
              onSetWeightingsFromSpacing={handleSetWeightingsFromSpacing}
              onGenerateSnapshots={(labels, weightHours) => {
                // Replace the axis wholesale — the builder has already confirmed
                // the discard, and a merged axis would misalign every profile.
                // With `weightHours` the weightings are written into the sheet's
                // objective / stores / generators columns (visible, PyPSA's own).
                setModel((prev) => ({
                  ...prev,
                  snapshots: labels.map((snapshot): GridRow => (
                    weightHours && weightHours > 0
                      ? { snapshot, objective: weightHours, stores: weightHours, generators: weightHours }
                      : { snapshot }
                  )),
                }));
                // Widen the run window to the axis just generated when it was
                // covering everything beforehand. Loading a model already does
                // this; the builder did not, so generating 3 snapshots into an
                // empty project left the window at 0→1 and the run solved one
                // hour of a three-hour model — a wrong answer with nothing on
                // screen to explain it. A window the user has deliberately
                // narrowed is left alone.
                const wasFullWindow = snapshotStart === 0 && snapshotEnd >= Math.max(1, model.snapshots.length);
                if (labels.length > 0) {
                  setMaxSnapshots(labels.length);
                  if (wasFullWindow) {
                    setSnapshotEnd(labels.length);
                    // The active scenario carries its own window and is re-applied
                    // on every load, so leaving its stale end behind would collapse
                    // the window back to one hour the next time the project opens.
                    setScenarioCatalog((current) => ({
                      ...current,
                      scenarios: current.scenarios.map((scenario) => (
                        scenario.id === current.activeScenarioId
                          && scenario.snapshotStart === 0
                          && scenario.snapshotEnd >= Math.max(1, model.snapshots.length)
                          ? { ...scenario, snapshotEnd: labels.length }
                          : scenario
                      )),
                    }));
                  }
                }
                requestStaticResync();
              }}
            />
          )}

          {tab === 'Model' && (
            <ModelView
              model={model}
              bounds={bounds}
              busIndex={busIndex}
              onApplyPlantChange={handleApplyPlantChange}
              onEditComposite={enabledModules.has('Composites') ? setCompositePopup : undefined}
              onOpenComposite={enabledModules.has('Composites') ? (plantId) => { setCompositeFocus(plantId ?? null); setTab('Composites'); } : undefined}
              onUpdateRow={updateRowValue}
              onAddRow={addRow}
              onDeleteRow={deleteRow}
              onAddColumn={addColumn}
              onDeleteColumn={deleteColumn}
              onRenameColumn={renameColumn}
              onClearTable={clearSheet}
              onImportTsSheet={handleImportTsSheet}
              onTsSheetChanged={refreshSeriesCounts}
              onBulkPaste={bulkPaste}
              modelIssues={modelIssues}
              jumpTo={jumpTo}
              currencySymbol={settings.currencySymbol}
              dateFormat={settings.dateFormat}
              seriesSheetCounts={sessionSeriesCounts}
              
              hasResults={Boolean(results)}
              onOpen={handleOpenWorkbook}
              onSave={saveWorkbook}
              onSaveAs={saveAsWorkbook}
              onImportProject={() => projectImportInputRef.current?.click()}
              onExportProject={handleExportProject}
              onExportProjectFile={() => { void handleExportProjectFile(); }}
              onOpenMasterModel={() => setMasterDialogOpen(true)}
              onImportCsvFolder={() => csvFolderImportInputRef.current?.click()}
              onExportCsvFolder={handleExportCsvFolder}
              onImportNetcdf={() => netcdfImportInputRef.current?.click()}
              onExportNetcdf={handleExportNetcdf}
              onImportHdf5={() => hdf5ImportInputRef.current?.click()}
              onExportHdf5={handleExportHdf5}
              onOpenPypsaIo={() => setPypsaIoOpen(true)}
            />
          )}

          {tab === 'Welcome' && (
            <WelcomeView
              onNavigate={setTab}
              onStartScratch={handleStartFromScratch}
              onLoadExample={handleLoadExample}
              onLoadStarterPack={handleLoadStarterPack}
            />
          )}

          {tab === 'Data' && enabledModules.has('Data') && (
            <DataView
              onApplyFragment={handleApplyImportedFragment}
              model={model}
              onSessionSync={handleSessionSync}
              onSessionReload={reloadSessionModel}
              onSetWeightingsFromSpacing={handleSetWeightingsFromSpacing}
            />
          )}

          {tab === 'Forge' && enabledModules.has('Forge') && (
            <ForgeView
              model={model}
              onApplySheets={(partial) => {
                setModel((prev) => ({ ...prev, ...partial }));
                requestStaticResync(); // Forge edits static sheets → sync the session
              }}
              onQueryEditPreview={handleQueryEditPreview}
              onQueryEditApply={handleQueryEditApply}
              onClusterPreview={handleClusterPreview}
              onClusterApply={handleClusterApply}
              onTemporalPreview={handleTemporalPreview}
              onTemporalApply={handleTemporalApply}
              onSetWeightingsFromSpacing={handleSetWeightingsFromSpacing}
              onReplaceModel={handleReplaceModel}
              backendRuns={backendRuns}
              onSessionSync={handleSessionSync}
              onSessionReload={reloadSessionModel}
              onScaleCarrierCapacity={handleScaleCarrierCapacity}
              onApplySeasonalRating={handleApplySeasonalRating}
              onAttachRenewableProfiles={handleAttachRenewableProfiles}
              onRetargetSnapshots={handleRetargetSnapshots}
              onForecastSnapshots={handleForecastSnapshots}
              onDriverForecast={handleDriverForecast}
              onEvDemand={handleEvDemand}
              onAttachHydroInflow={handleAttachHydroInflow}
            />
          )}

          {tab === 'Analytics' && (
            <AnalyticsView
              analyticsSubTab={analyticsSubTab}
              onAnalyticsSubTabChange={setAnalyticsSubTab}
              validateResult={validateResult}
              modelIssues={modelIssues}
              onValidate={() => { setDryRun(true); setRunDialogOpen(true); }}
              onRun={() => { setDryRun(false); setRunDialogOpen(true); }}
              onSessionSync={handleSessionSync}
              onNavigateToTable={(sheet, rowIndex) => {
                setTab('Model');
                setJumpTo({ sheet, rowIndex });
              }}
              displayResults={displayResults}
              filename={filename}
              model={analyticsModel}
              bounds={analyticsBounds}
              busIndex={analyticsBusIndex}
              analyticsFocus={analyticsFocus}
              setAnalyticsFocus={setAnalyticsFocus}
              chartSections={chartSections}
              setChartSections={setChartSections}
              dispatchRows={systemDispatchRows}
              dispatchSeries={systemDispatchSeries}
              storageRows={storageRows}
              currencySymbol={settings.currencySymbol}
              pathwayConfig={pathwayConfig}
              onSelectedPeriodChange={(period) => setPathwayConfig((current) => ({ ...current, selectedPeriod: period }))}
              onNeedSeries={setNeededRunWindows}
              onNeedAssets={setNeededAssetKinds}
              periodStatus={periodStatus}
              backendRuns={backendRuns}
              activeRunName={activeRunName}
            />
          )}

          {tab === 'PhysicalRisk' && enabledModules.has('PhysicalRisk') && (
            <PhysicalRiskView
              subTab={physicalRiskSubTab}
              onSubTabChange={setPhysicalRiskSubTab}
            />
          )}

          {tab === 'Siting' && enabledModules.has('Siting') && (
            <SitingView
              model={model}
              bounds={bounds}
              onApplyFragment={handleApplyImportedFragment}
              expansionResults={displayResults?.expansionResults ?? null}
              currencySymbol={settings.currencySymbol}
              discountRate={settings.discountRate}
              runName={activeRunName}
              period={selectedPeriod}
              handoff={sitingHandoff}
              onClearHandoff={() => setSitingHandoff(null)}
            />
          )}

          {tab === 'Screening' && enabledModules.has('Screening') && (
            <ScreeningView
              model={model}
              onApplyFragment={handleApplyImportedFragment}
              currencySymbol={settings.currencySymbol}
              discountRate={settings.discountRate}
              runName={activeRunName}
              onOpenInSiting={enabledModules.has('Siting') ? handleOpenInSiting : undefined}
            />
          )}

          {compositePopup && enabledModules.has('Composites') && (
            <CompositeEditModal
              model={model}
              plantId={compositePopup}
              discountRate={settings.discountRate}
              onApply={handleApplyPlantChange}
              onClose={() => setCompositePopup(null)}
              onOpenInComposites={(plantId) => { setCompositeFocus(plantId); setTab('Composites'); }}
            />
          )}

          {tab === 'Composites' && enabledModules.has('Composites') && (
            <CompositesView
              model={model}
              discountRate={settings.discountRate}
              currencySymbol={settings.currencySymbol}
              onApplyPlantChange={handleApplyPlantChange}
              focusPlantId={compositeFocus}
              onFocusHandled={() => setCompositeFocus(null)}
            />
          )}

          {tab === 'ControlPanel' && enabledModules.has('ControlPanel') && <ControlPanelView />}

          {tab === 'Chain' && enabledModules.has('Chain') && (
            <ChainView
              model={model}
              hasModel={Object.values(model).some((rows) => Array.isArray(rows) && rows.length > 0)}
              onSessionSync={handleSessionSync}
              onSessionRefresh={refreshStaticFromSession}
              buildRunBody={buildExportBody}
              jobs={queueJobs}
              onQueued={refreshQueue}
            />
          )}

          {tab === 'History' && (
            <div className="analytics-view">
              <div className="analytics-view-main">
                <ViewPaneHeader variant="analytics">
                  <nav className="subnav">
                    <button
                      className={`subnav-btn${historySubTab === 'Queue' ? ' subnav-btn--active' : ''}`}
                      onClick={() => setHistorySubTab('Queue')}
                    >
                      Queue{queueJobs.length > 0 ? ` (${queueJobs.length})` : ''}
                    </button>
                    <button
                      className={`subnav-btn${historySubTab === 'History' ? ' subnav-btn--active' : ''}`}
                      onClick={() => setHistorySubTab('History')}
                    >
                      History
                    </button>
                    <button
                      className={`subnav-btn${historySubTab === 'Edits' ? ' subnav-btn--active' : ''}`}
                      onClick={() => setHistorySubTab('Edits')}
                    >
                      Edits
                    </button>
                  </nav>
                </ViewPaneHeader>
                {historySubTab === 'Edits' ? (
                  <JournalView onSessionChanged={reloadSessionModel} />
                ) : historySubTab === 'Queue' ? (
                  <QueueView
                    jobs={queueJobs}
                    concurrency={queueConcurrency}
                    cpuCount={queueCpuCount}
                    onSetConcurrency={(n) => void handleSetQueueConcurrency(n)}
                    onCancel={handleCancelQueueItem}
                    onRerun={handleRerunQueueItem}
                    onImport={handleImportQueueItem}
                    onDelete={handleDeleteQueueItem}
                  />
                ) : (
                  <HistoryView
                    backendRuns={backendRuns}
                    onViewSelected={handleViewSelectedRuns}
                    onImportBackendRun={(name) => void handleOpenBackendRun(name, { asProject: true, restoreConstraints: true })}
                    onImportResult={() => resultImportInputRef.current?.click()}
                    convertingImports={convertingImports}
                    runActivity={runActivity}
                    onDownloadBackendXlsx={handleDownloadBackendXlsx}
                    onExportBackendProject={handleExportBackendProject}
                    onDeleteBackendRuns={handleDeleteBackendRuns}
                    onRenameBackendRun={(name, newName) => void handleRenameBackendRun(name, newName)}
                    onReload={() => void refreshBackendRuns()}
                  />
                )}
              </div>
            </div>
          )}

          {tab === 'Plugins' && (
            <PluginsView
              host={frontendPlugins}
              model={model}
              onBackendModelBuilt={async (meta) => {
                // A backend plugin already wrote the model into the session;
                // rehydrate the editor (static sheets only — series stay server-
                // side) and jump to the Model tab so the user sees the result.
                try {
                  const savedModel = await getSessionFullModel({ staticOnly: true });
                  if (savedModel) resetForNewModel(savedModel, meta.filename, { pushToSession: false });
                  // The static rehydrate carries no series, so learn the session's
                  // temporal sheets from its meta — otherwise the Model tree would
                  // hide them and they'd look "missing" (they're solved either way).
                  await refreshSeriesCounts();
                  setTab('Model');
                } catch {
                  showToast('Built, but the editor could not reload from the session.', 'error');
                }
              }}
              onReplaceModel={(next) => resetForNewModel(next)}
              onMergeSheets={(sheets) => {
                // A plugin's contributed sheets must reach the BACKEND session
                // (the source of truth), not just the in-memory workbook —
                // otherwise the relayed model would be lost on the next run,
                // which submits by sessionId. Merge locally for the preview,
                // then relay the merged static sheets; if there's no session
                // yet, fall back to a full put.
                const next = { ...model, ...sheets };
                setModel(next);
                void putStaticModel(next).catch(() => {
                  void putSessionModel(next, { filename }).catch(() => { /* best-effort */ });
                });
              }}
              customDsl={customDsl}
              onCustomDslChange={setCustomDsl}
              results={displayResults}
            />
          )}

          {activeExternalModule && (
            <ExternalModuleHost key={activeExternalModule.manifest.id} module={activeExternalModule} />
          )}

          {tab === 'Reporting' && enabledModules.has('Reporting') && <ReportingView />}

          {tab === 'Training' && enabledModules.has('Training') && (
            <TrainingView
              onNavigate={setTab}
              onStartGuide={startGuide}
              activeId={trainingActiveId}
              onActiveIdChange={setTrainingActiveId}
              progressById={trainingProgress}
              onProgressByIdChange={setTrainingProgress}
              openSection={trainingSection}
              onOpenSectionChange={setTrainingSection}
              modelSummary={{
                filename,
                buses: model.buses?.length ?? 0,
                generators: model.generators?.length ?? 0,
                loads: model.loads?.length ?? 0,
                snapshots: model.snapshots?.length ?? 0,
              }}
              onClearModel={async () => {
                // Same effect as Clear in the file menu: drop the model on both sides,
                // keep settings, history and plugins. The banner confirms first.
                resetForNewModel(createEmptyWorkbook(), 'untitled.xlsx');
                setFileHandle(null);
                void clearSessionModel();
                await clearSessionModelOnly();
                setStatus('Model cleared. Settings kept.');
              }}
              onLoadExample={(id) => handleLoadExample(id, { stayOnTab: true })}
            />
          )}
        </div>
      </div>

      {/* ── Run dialog ── */}
      <RunDialog
        open={runDialogOpen}
        onClose={() => setRunDialogOpen(false)}
        forceLp={forceLp}
        dryRun={dryRun}
        activeScenarioLabel={activeScenario?.label ?? null}
        activeConstraintCount={constraints.filter((row) => row.enabled).length}
        snapshotStart={snapshotStart}
        snapshotEnd={snapshotEnd}
        pathwayConfig={pathwayConfig}
        rollingConfig={rollingConfig}
        samplingConfig={samplingConfig}
        resolution={workbookResolution(model.snapshots)}
        onApplyResolution={handleApplyResolution}
        onForceLpChange={setForceLp}
        onDryRunChange={setDryRun}
        onRun={() => void handleRunModel(false)}
        onQueueNext={() => void handleRunModel(true)}
        onAddScenario={() => void handleAddScenarioFromConsole()}
        onExportLp={() => void handleExportLp()}
        exportLpBusy={exportLpBusy}
      />

      {/* ── Training walkthrough overlay ──
        Root-level so it outlives a view switch, and pointer-transparent so the
        control it rings stays clickable while it is being explained. */}
      {guide && (
        <SpotlightOverlay
          stops={guide.stops}
          index={guide.index}
          onIndexChange={(i) => setGuide((g) => (g ? { ...g, index: i } : g))}
          onClose={() => setGuide(null)}
          onComplete={completeGuide}
        />
      )}

      {/* Guided tour: offers itself on first run, driven by features/training/tour/steps.ts. */}
      <TourHost
        ctx={{
          tab, hasModel: hasNetwork(model), runDialogOpen,
          activeJobs: activeQueueJobs.length, runCount: backendRuns.length, hasResults: !!displayResults,
        }}
        ready={sessionBootChecked}
        onNavigate={(t) => setTab(t)}
      />

      {/* ── Master model dialog (import multi-year master → derive by filter) ── */}
      <PypsaIoDialog
        open={pypsaIoOpen}
        onClose={() => setPypsaIoOpen(false)}
        onImported={handlePypsaIoImported}
        onExport={handlePypsaIoExport}
        showToast={showToast}
      />

      <MasterModelDialog
        open={masterDialogOpen}
        onClose={() => setMasterDialogOpen(false)}
        onDerived={handleMasterDerived}
        showToast={showToast}
      />
    </div>
  );
}

function App() {
  return (
    <ErrorBoundary>
      <ToastProvider>
        <DialogProvider>
          <AppInner />
        </DialogProvider>
      </ToastProvider>
    </ErrorBoundary>
  );
}

export default App;
