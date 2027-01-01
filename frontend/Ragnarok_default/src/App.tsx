import { useCallback, useState } from 'react';
import 'leaflet/dist/leaflet.css';
import 'react-calendar/dist/Calendar.css';
import { useFrontendPlugins } from 'plugins/frontendPlugins';
import { PluginsView } from 'plugins/PluginsView';
import { usePluginModelActions } from 'plugins/usePluginModelActions';
import { usePluginStorageNotice } from 'plugins/usePluginStorageNotice';
import { useClearModel } from 'app/session/useClearModel';
import { useModelLoad } from 'app/session/useModelLoad';
import { useOutsideChanges } from 'app/session/useOutsideChanges';
import { useSessionRestore } from 'app/session/useSessionRestore';
import { useWorkingModel } from 'app/session/useWorkingModel';
import { reloadPage } from 'app/project_settings/logic/reload';
import { experimentalEntriesUsedByProject } from 'app/project_settings/logic/experimental';
import { ExperimentalSwitch, useTellServer } from 'app/project_settings/ExperimentalSwitch';
import { ExperimentalProjectBanner, HiddenPlaceBanner } from 'app/project_settings/ExperimentalBanner';
import { SettingProblemsBanner } from 'app/project_settings/SettingProblems';
import { useSettings } from 'settings/useSettings';
import { ForgeView } from 'tools/forge/ForgeView';
import { useForgeActions } from 'tools/forge/useForgeActions';
import { DataView } from 'tools/data/DataView';
import { useImportedFragments } from 'tools/data/useImportedFragments';
import { MasterModelDialog } from 'tools/master/MasterModelDialog';
import { useWorkingModelIssues } from 'model/check/useWorkingModelIssues';
import { CompositeEditModal } from 'app/composites/CompositeEditModal';
import { useComposites } from 'app/composites/useComposites';
import { CompositesTabs } from 'component/composites/CompositesTabs';
import { useProjectFiles } from 'file/files/project_file/useProjectFiles';
import { useWorkbookFile } from 'file/files/project_file/useWorkbookFile';
import { PypsaIoDialog } from 'file/files/pypsa_io/PypsaIoDialog';
import { usePypsaFiles } from 'file/files/pypsa_io/usePypsaFiles';
import { WelcomeView } from 'file/files/WelcomeView';
import { BuildView } from 'model/build/BuildView';
import { ModelView } from 'model/editor/ModelView';
import { useModelFacts } from 'model/editor/useModelFacts';
import { useSheetEdits } from 'model/editor/useSheetEdits';
import { MarketSimView } from 'structure/stages/market_clock/MarketSimView';
import { ControlPanelView } from 'market/policy/constraints/control_panel/ControlPanelView';
import { AnalyticsView } from 'results/results/analytics/AnalyticsView';
import { useShownRun } from 'results/results/analytics/useShownRun';
import { PhysicalRiskSubTab, PhysicalRiskView } from 'results/analysis/climate_risk/PhysicalRiskView';
import { SitingView } from 'component/renewables/siting/SitingView';
import { ChainView } from 'structure/stages/chain/ChainView';
import { workbookResolution } from 'model/time/logic/resolution';
import { normalizeRollingConfig } from 'structure/horizon/logic/rolling';
import { normalizeSamplingConfig } from 'structure/horizon/logic/sampling';
import { useTimeAxisActions } from 'model/time/useTimeAxisActions';
import { RunDialog } from 'run/queue/RunDialog';
import { withBlocks } from 'run/queue/logic/runChoice';
import { RunningMenu, useCompanyRuns } from 'run/queue/RunningMenu';
import { useRunBox } from 'run/queue/useRunBox';
import { FlowView } from 'run/flow/FlowView';
import { useFlowFile } from 'run/flow/useFlowFile';
import { useRunQueue } from 'run/queue/useRunQueue';
import { useRunSubmit } from 'run/queue/useRunSubmit';
import { useConfigSheets } from 'run/scenarios/useConfigSheets';
import { useModelRestore } from 'run/scenarios/useModelRestore';
import { useRunControls } from 'run/scenarios/useRunControls';
import { useScenarios } from 'run/scenarios/useScenarios';
import { HistoryTab } from 'results/results/history/HistoryTab';
import type { HistorySubTab } from 'results/results/history/HistoryTab';
import { useOpenRun } from 'results/results/history/useOpenRun';
import { useStoredRuns } from 'results/results/history/useStoredRuns';
import { ReportingView } from 'results/results/reporting/ReportingView';
import { ResumeTutorialButton } from 'training/ResumeTutorialButton';
import { SpotlightOverlay } from 'training/SpotlightOverlay';
import { hasNetwork } from 'training/tour/engine';
import { TourButton } from 'training/tour/TourButton';
import { TourHost } from 'training/tour/TourHost';
import { TrainingView } from 'training/TrainingView';
import { useTraining } from 'training/useTraining';
import { DialogProvider } from 'app/components/Dialog';
import { ToastProvider, useToast } from 'app/components/Toast';
import { usePersistedState } from 'app/hooks/usePersistedState';
import { ErrorBoundary } from 'app/shell/ErrorBoundary';
import { ExternalModuleHost } from 'app/shell/tabs/external/ExternalModuleHost';
import { FunctionPage, pageOfTab } from 'app/shell/FunctionPage';
import type { SectionProps } from 'app/shell/tabs/sectionProps';
import { TopBar } from 'app/shell/TopBar';
import { useLeaveGuard } from 'app/shell/useLeaveGuard';
import { useViews } from 'app/shell/useViews';
import { placeOf } from 'app/shell/tabs/registry';
import { openPageOf } from 'app/shell/tabs/savedPlace';
import { flushAppState } from 'app/project_settings/logic/appState';
import type { WorkspaceTab } from 'app/types';
import { getNewRowDefaults, SETTINGS_DEFAULTS } from 'app/constants';



function AppInner() {
  const { showToast } = useToast();
  const [settings, updateSettings] = useSettings();
  const [status, setStatus] = useState('Ready. Open a workbook or import a project.');
  const views = useViews(settings.showExperimental);
  useTellServer(settings.showExperimental);
  const { tab, setTab, externalModules, activeExternalModule, openItem, openFunction } = views;
  const workingModel = useWorkingModel({ settings, tab });
  const {
    model, setModel, requestStaticResync, modelPushesInFlight, sessionBootChecked, sessionSeriesCounts, refreshSeriesCounts, handleSessionSync,
  } = workingModel;
  const runControls = useRunControls({ settings, updateSettings });
  const {
    maxSnapshots, snapshotStart, setSnapshotStart, snapshotEnd, setSnapshotEnd, snapshotWeight, setSnapshotWeight, constraints, setConstraints,
    carbonPrice, setCarbonPrice, forceLp, setForceLp, dryRun, setDryRun, pathwayConfig, setPathwayConfig, rollingConfig, setRollingConfig,
    samplingConfig, setSamplingConfig, customDsl, setCustomDsl, stochasticConfig, setStochasticConfig, sclopfConfig, setSclopfConfig, dayAheadConfig, setDayAheadConfig,
    retirementConfig, setRetirementConfig, capacityMarketConfig, setCapacityMarketConfig, procurementConfig, setProcurementConfig, reserveConfig,
    setReserveConfig, outageMcConfig, setOutageMcConfig, correlatedSamplingConfig, setCorrelatedSamplingConfig, rampConfig, setRampConfig,
    elccConfig, setElccConfig, convergenceConfig, setConvergenceConfig, lmpDecompositionConfig, setLmpDecompositionConfig, powerFlowConfig,
    setPowerFlowConfig, marketSimConfig, setMarketSimConfig, contingencyConfig, setContingencyConfig, mgaConfig, setMgaConfig, merchantConfig,
    setMerchantConfig, ownerColumn, setOwnerColumn, financeConfig, setFinanceConfig, bidStrategyConfig, setBidStrategyConfig, assetSwapConfig,
    setAssetSwapConfig, essConfig, setEssConfig, ppaConfig, setPpaConfig, demandResponseConfig, setDemandResponseConfig, carbonPriceSchedule,
    setCarbonPriceSchedule, carbonLibrary, setCarbonLibrary,
  } = runControls;
  const runBox = useRunBox({
    sync: async () => {
      if (!(await workingModel.modelPushRef.current)) throw new Error('The model has not reached the backend session. Reload the model and retry.');
      await Promise.all([handleSessionSync(), flushAppState()]);
    },
    openPage: () => openPageOf(tab),
    functionOfItem: (item) => placeOf(item)?.fn.id,
    saved: { forceLp, dryRun },
  });
  const { openBox: openRunBox, close: closeRunBox } = runBox;
  const openRunConditions = useCallback(() => openRunBox({ at: 'conditions' }), [openRunBox]);
  const training = useTraining({ setTab, openItem, openRunConditions, closeRunBox });
  const {
    guide, setGuide, startGuide, completeGuide, trainingActiveId, setTrainingActiveId, trainingProgress, setTrainingProgress, trainingSection,
    setTrainingSection,
  } = training;
  const scenarios = useScenarios({ settings, runControls, setStatus });
  const {
    scenarioCatalog, setScenarioCatalog, activeScenario, scenarioDirty, filename, handleSelectScenario, handleDuplicateScenario,
    handleUpdateActiveScenarioFromCurrent, handleDeleteScenario, handleRenameScenario, handleScenarioNotesChange, handleAddScenarioFromConsole,
  } = scenarios;
  const shownRun = useShownRun({ settings, workingModel, runControls });
  const {
    analyticsSubTab, setAnalyticsSubTab, results, analyticsFocus, setAnalyticsFocus, chartSections, setChartSections, activeRunName,
    setNeededRunWindows, setNeededAssetKinds, validateResult, analyticsModel, analyticsBounds, analyticsBusIndex, selectedPeriod, periodStatus,
    displayResults, systemDispatchRows, systemDispatchSeries, storageRows,
  } = shownRun;
  const restore = useModelRestore({ settings, runControls, scenarios, shownRun });
  const modelLoad = useModelLoad({ settings, workingModel, restore });
  const { resetForNewModel, reloadSessionModel, refreshStaticFromSession } = modelLoad;
  const { settingsPendingReload, setSettingsPendingReload } = useOutsideChanges({ restore, modelLoad });
  useConfigSheets({ workingModel, runControls, scenarios });
  useSessionRestore({ workingModel, restore, modelLoad, setStatus });
  const { bounds, busIndex, carbonCheck, merchantOwners, modelCarriers, modelBuses } = useModelFacts({ workingModel, runControls });
  const { modelIssues } = useWorkingModelIssues({ workingModel });
  const importedFragments = useImportedFragments({ workingModel, setStatus, setTab });
  const { handleApplyImportedFragment, handleLoadStarterPack } = importedFragments;
  const composites = useComposites({ workingModel, setStatus });
  const { compositeFocus, setCompositeFocus, compositeBus, setCompositeBus, compositePopup, setCompositePopup, handleApplyConversion, handleApplyPlantChange } = composites;
  const {
    updateRowValue, bulkPaste, editRows, addRow, deleteRow, reorderRow, addColumn, deleteColumn, renameColumn, clearSheet, handleImportTsSheet,
  } = useSheetEdits({ settings, workingModel, composites, setStatus });
  const storedRuns = useStoredRuns({ tab, shownRun, setStatus });
  const { backendRuns } = storedRuns;
  const openRun = useOpenRun({ settings, updateSettings, workingModel, runControls, scenarios, shownRun, modelLoad, storedRuns, setStatus, setTab });
  const { resultImportInputRef, handleImportResultXlsx } = openRun;
  const runQueue = useRunQueue({ settings, updateSettings, workingModel, runControls, modelLoad, storedRuns, setTab, setStatus });
  const {
    queueJobs, activeQueueJobs, queueConcurrency, queueCpuCount, refreshQueue, handleSetQueueConcurrency, handleCancelQueueItem, handleRerunQueueItem,
    handleImportQueueItem, handleDeleteQueueItem,
  } = runQueue;
  const companyRuns = useCompanyRuns(Math.max(500, (settings.queuePollSeconds ?? SETTINGS_DEFAULTS.queuePollSeconds) * 1000));
  const runSubmit = useRunSubmit({
    settings, workingModel, runControls, scenarios, shownRun, runQueue, setStatus, closeRunBox, onCompaniesStarted: () => void companyRuns.refresh(),
    onFlowStarted: () => openItem('Flow'),
  });
  const { buildExportBody, batchBusy, handleRunBatch, handleRunModel, exportLpBusy, handleExportLp } = runSubmit;
  const workbookFile = useWorkbookFile({ settings, workingModel, scenarios, modelLoad, runSubmit, setStatus });
  const { fileInputRef, handleImport, handleOpenWorkbook, saveWorkbook, saveAsWorkbook } = workbookFile;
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
  const { flowImportInputRef, handleImportFlow, handleExportFlow } = useFlowFile({
    setStatus,
    setTab,
    onModelReload: reloadSessionModel,
  });
  const {
    handleClusterPreview, handleClusterApply, handleTemporalPreview, handleTemporalApply, handleScaleCarrierCapacity, handleQueryEditPreview,
    handleQueryEditApply, handleRetargetSnapshots, handleForecastSnapshots, handleDriverForecast, handleEvDemand, handleReplaceModel,
    handleAttachHydroInflow, handleApplySeasonalRating, handleAttachRenewableProfiles,
  } = useForgeActions({ workingModel, runControls, shownRun, modelLoad, importedFragments });
  const {
    handleApplyResolution, handleSetWeightingsFromSpacing, handleMakeNonCyclic, handleGenerateSnapshots,
  } = useTimeAxisActions({ workingModel, runControls, scenarios, shownRun, modelLoad });
  const { clearModel, handleClearModel, handleClearCache } = useClearModel({ modelLoad, setFileHandle: workbookFile.setFileHandle, setStatus });
  useLeaveGuard({ workingModel, hasJobs: queueJobs.length > 0 });
  usePluginStorageNotice();
  const { handleBackendModelBuilt, handleMergeSheets } = usePluginModelActions({ workingModel, scenarios, modelLoad, setTab });

  const [physicalRiskSubTab, setPhysicalRiskSubTab] = usePersistedState<PhysicalRiskSubTab>('ui:physical-risk-subtab', 'Assets');
  // History sub-navigation: the stored runs, or the journal of edits.
  const [historySubTab, setHistorySubTab] = usePersistedState<HistorySubTab>('ui:history-subtab', 'History');
  // Master-model dialog (Model toolbar → Master…): import a multi-year master
  // and derive a filtered working model from it.
  const [masterDialogOpen, setMasterDialogOpen] = useState(false);
  const [jumpTo, setJumpTo] = useState<{ sheet: string; rowIndex: number } | null>(null);

  const frontendPlugins = useFrontendPlugins();

  const forge: SectionProps['forge'] = {
    currencySymbol: settings.currencySymbol,
    model,
    onApplySheets: (partial) => {
      setModel((prev) => ({ ...prev, ...partial }));
      requestStaticResync(); // Forge edits static sheets → sync the session
    },
    onQueryEditPreview: handleQueryEditPreview,
    onQueryEditApply: handleQueryEditApply,
    onClusterPreview: handleClusterPreview,
    onClusterApply: handleClusterApply,
    onTemporalPreview: handleTemporalPreview,
    onTemporalApply: handleTemporalApply,
    onSetWeightingsFromSpacing: handleSetWeightingsFromSpacing,
    onReplaceModel: handleReplaceModel,
    backendRuns,
    onSessionSync: handleSessionSync,
    onSessionReload: refreshStaticFromSession,
    onScaleCarrierCapacity: handleScaleCarrierCapacity,
    onApplySeasonalRating: handleApplySeasonalRating,
    onAttachRenewableProfiles: handleAttachRenewableProfiles,
    onRetargetSnapshots: handleRetargetSnapshots,
    onForecastSnapshots: handleForecastSnapshots,
    onDriverForecast: handleDriverForecast,
    onEvDemand: handleEvDemand,
    onAttachHydroInflow: handleAttachHydroInflow,
  };
  const market: SectionProps['market'] = {
    model,
    onEdit: editRows,
    pollSeconds: settings.queuePollSeconds ?? SETTINGS_DEFAULTS.queuePollSeconds,
    onOpenChain: () => setTab('Chain'),
    onOpenFunction: (id) => (id === 'structure/stages' ? setTab('MarketSim') : openFunction(id)),
  };
  const files: SectionProps['files'] = {
    hasResults: Boolean(results),
    onOpen: handleOpenWorkbook,
    onSave: saveWorkbook,
    onSaveAs: saveAsWorkbook,
    onImportProject: () => projectImportInputRef.current?.click(),
    onExportProject: handleExportProject,
    onExportProjectFile: () => { void handleExportProjectFile(); },
    onOpenMasterModel: () => setMasterDialogOpen(true),
    onImportCsvFolder: () => csvFolderImportInputRef.current?.click(),
    onExportCsvFolder: handleExportCsvFolder,
    onImportNetcdf: () => netcdfImportInputRef.current?.click(),
    onExportNetcdf: handleExportNetcdf,
    onImportHdf5: () => hdf5ImportInputRef.current?.click(),
    onExportHdf5: handleExportHdf5,
    onOpenPypsaIo: () => setPypsaIoOpen(true),
    onImportFlow: () => flowImportInputRef.current?.click(),
    onExportFlow: () => { void handleExportFlow(false); },
  };
  const queue: SectionProps['queue'] = {
    jobs: queueJobs,
    concurrency: queueConcurrency,
    cpuCount: queueCpuCount,
    onSetConcurrency: (n) => void handleSetQueueConcurrency(n),
    onCancel: handleCancelQueueItem,
    onRerun: handleRerunQueueItem,
    onImport: handleImportQueueItem,
    onDelete: handleDeleteQueueItem,
  };
  /** What the sections of every part read and write; the page of a function hands it on. */
  const sections: SectionProps = {
    onNavigate: openItem,
    model,
    scenarioCatalog,
    activeScenarioLabel: activeScenario?.label ?? null,
    scenarioDirty,
    onSelectScenario: handleSelectScenario,
    onCreateScenarioFromCurrent: () => void handleAddScenarioFromConsole(),
    onDuplicateScenario: handleDuplicateScenario,
    onUpdateActiveScenarioFromCurrent: handleUpdateActiveScenarioFromCurrent,
    onDeleteScenario: handleDeleteScenario,
    onRenameScenario: handleRenameScenario,
    onScenarioNotesChange: handleScenarioNotesChange,
    maxConcurrency: queueCpuCount,
    batchBusy,
    onScenarioCatalogChange: setScenarioCatalog,
    onRunBatch: handleRunBatch,
    onGoToComparison: () => { setTab('Analytics'); setAnalyticsSubTab('Comparison'); },
    pathwayConfig,
    onPathwayConfigChange: setPathwayConfig,
    rollingConfig,
    onRollingConfigChange: (config) => setRollingConfig(normalizeRollingConfig(config)),
    samplingConfig,
    onSamplingConfigChange: (config) => setSamplingConfig(normalizeSamplingConfig(config)),
    stochasticConfig,
    onStochasticConfigChange: setStochasticConfig,
    sclopfConfig,
    onSclopfConfigChange: setSclopfConfig,
    dayAheadConfig,
    onDayAheadConfigChange: setDayAheadConfig,
    retirementConfig,
    onRetirementConfigChange: setRetirementConfig,
    capacityMarketConfig,
    onCapacityMarketConfigChange: setCapacityMarketConfig,
    procurementConfig,
    onProcurementConfigChange: setProcurementConfig,
    procurementResult: results?.procurement ?? null,
    onAddOnBus: (sheet, bus) => {
      const rowIndex = (model[sheet] ?? []).length;
      void editRows(sheet, [{ op: 'addRow', values: { ...getNewRowDefaults(sheet), bus } }]);
      setTab('Model');
      setJumpTo({ sheet, rowIndex });
    },
    onBuildOnBus: (view, bus) => { setCompositeBus(bus); setTab(view as WorkspaceTab); },
    onApplyConversion: handleApplyConversion,
    reserveConfig,
    onReserveConfigChange: setReserveConfig,
    outageMcConfig,
    onOutageMcConfigChange: setOutageMcConfig,
    correlatedSamplingConfig,
    onCorrelatedSamplingConfigChange: setCorrelatedSamplingConfig,
    rampConfig,
    onRampConfigChange: setRampConfig,
    elccConfig,
    onElccConfigChange: setElccConfig,
    convergenceConfig,
    onConvergenceConfigChange: setConvergenceConfig,
    lmpDecompositionConfig,
    onLmpDecompositionConfigChange: setLmpDecompositionConfig,
    powerFlowConfig,
    onPowerFlowConfigChange: setPowerFlowConfig,
    marketSimConfig,
    onMarketSimConfigChange: setMarketSimConfig,
    contingencyConfig,
    onContingencyConfigChange: setContingencyConfig,
    mgaConfig,
    onMgaConfigChange: setMgaConfig,
    merchantConfig,
    onMerchantConfigChange: setMerchantConfig,
    bidStrategyConfig,
    onBidStrategyConfigChange: setBidStrategyConfig,
    assetSwapConfig,
    onAssetSwapConfigChange: setAssetSwapConfig,
    essConfig,
    onEssConfigChange: setEssConfig,
    ppaConfig,
    onPpaConfigChange: setPpaConfig,
    demandResponseConfig,
    onDemandResponseConfigChange: setDemandResponseConfig,
    modelCarriers,
    modelBuses,
    merchantOwners,
    ownerColumn,
    onOwnerColumnChange: setOwnerColumn,
    financeConfig,
    onFinanceConfigChange: setFinanceConfig,
    maxSnapshots,
    snapshotStart,
    snapshotEnd,
    snapshotWeight,
    onSnapshotStartChange: setSnapshotStart,
    onSnapshotEndChange: setSnapshotEnd,
    onSnapshotWeightChange: setSnapshotWeight,
    onApplyResolution: handleApplyResolution,
    onSetWeightingsFromSpacing: handleSetWeightingsFromSpacing,
    onMakeNonCyclic: handleMakeNonCyclic,
    onSessionSync: handleSessionSync,
    onSessionReload: refreshStaticFromSession,
    carbonPrice,
    onCarbonPriceChange: setCarbonPrice,
    carbonPriceSchedule,
    onCarbonPriceScheduleChange: setCarbonPriceSchedule,
    carbonLibrary,
    onCarbonLibraryChange: setCarbonLibrary,
    carbonCheck,
    constraints,
    onConstraintsChange: setConstraints,
    customDsl,
    onCustomDslChange: setCustomDsl,
    appliedConstraints: displayResults?.appliedConstraints,
    onUpdateRow: updateRowValue,
    onAddRow: addRow,
    onDeleteRow: deleteRow,
    dateFormat: settings.dateFormat,
    onDateFormatChange: (f) => updateSettings({ dateFormat: f }),
    currencyCode: settings.currencyCode,
    currencySymbol: settings.currencySymbol,
    onCurrencyChange: (code, symbol) => updateSettings({ currencyCode: code, currencySymbol: symbol }),
    discountRate: settings.discountRate,
    onDiscountRateChange: (v) => updateSettings({ discountRate: v }),
    onWorkbookChanged: () => { void refreshStaticFromSession(); },
    enableLoadShedding: settings.enableLoadShedding,
    onEnableLoadSheddingChange: (v) => updateSettings({ enableLoadShedding: v }),
    loadSheddingCost: settings.loadSheddingCost,
    onLoadSheddingCostChange: (v) => updateSettings({ loadSheddingCost: v }),
    showExperimental: settings.showExperimental,
    onShowExperimentalChange: (v) => updateSettings({ showExperimental: v }),
    solverThreads: settings.solverThreads,
    solverType: settings.solverType,
    solveAcceptance: settings.solveAcceptance,
    objectiveAutoScale: settings.objectiveAutoScale,
    backend: settings.backend,
    onBackendChange: (v) => updateSettings({ backend: v }),
    advancedSolve: settings.advancedSolve,
    onAdvancedSolveChange: (v) => updateSettings({ advancedSolve: v }),
    limits: settings.limits,
    onLimitsChange: (v) => updateSettings({ limits: v }),
    moduleConfigs: { networkConfig: settings.networkConfig, sitingScreeningConfig: settings.sitingScreeningConfig },
    onModuleConfigChange: (key, v) => updateSettings({ [key]: v } as Partial<typeof settings>),
    onThresholdsChange: (v) => updateSettings({ thresholds: v }),
    queuePollSeconds: settings.queuePollSeconds,
    onSolverThreadsChange: (v) => updateSettings({ solverThreads: v }),
    onSolverTypeChange: (v) => updateSettings({ solverType: v }),
    onSolveAcceptanceChange: (v) => updateSettings({ solveAcceptance: v }),
    onObjectiveAutoScaleChange: (v) => updateSettings({ objectiveAutoScale: v }),
    onQueuePollSecondsChange: (v) => updateSettings({ queuePollSeconds: v }),
    externalModules,
    onCarrierColorChange: (rowIndex, color) => updateRowValue('carriers', rowIndex, 'color', color),
    onCarrierReorder: (fromIndex, toIndex) => reorderRow('carriers', fromIndex, toIndex),
    lineCount: model.lines.length,
    transformerCount: model.transformers.length,
    forge,
    market,
    files,
    queue,
  };

  const usedExperimental = settings.showExperimental
    ? []
    : experimentalEntriesUsedByProject(
        model as unknown as Record<string, unknown>,
        {
          ...settings.advancedSolve,
          pathwayConfig,
          rollingConfig,
          samplingConfig,
          stochasticConfig,
          mgaConfig,
          securityConstrainedConfig: sclopfConfig,
          powerFlowConfig,
          contingencyConfig,
          rampConfig,
          retirementConfig,
          demandResponseConfig,
          dayAheadConfig,
          capacityMarketConfig,
          procurementConfig,
          marketSimConfig,
          bidStrategyConfig,
          outageMcConfig,
          correlatedSamplingConfig,
          elccConfig,
          convergenceConfig,
          assetSwapConfig,
          essConfig,
        },
      );

  return (
    <ExperimentalSwitch.Provider value={settings.showExperimental}>
    <div className="studio-shell">
      <div className="app-banners">
        {!settingsPendingReload && !pageOfTab(tab) && (
          <SettingProblemsBanner onOpen={openItem} />
        )}
        {!settingsPendingReload && !settings.showExperimental && usedExperimental.length > 0 && (
          <ExperimentalProjectBanner
            entries={usedExperimental}
            onEnable={() => updateSettings({ showExperimental: true })}
          />
        )}
        {views.hiddenPlace && (
          <HiddenPlaceBanner
            place={views.hiddenPlace}
            onEnable={() => { updateSettings({ showExperimental: true }); views.openHidden(); }}
            onClose={views.closeHidden}
          />
        )}
        {settingsPendingReload && (
          <div className="settings-reload-banner" role="status">
            <span>An agent changed this project’s settings.</span>
            <button type="button" className="tb-btn" onClick={reloadPage}>Reload to apply</button>
            <button type="button" className="tb-btn tb-btn--muted" onClick={() => setSettingsPendingReload(false)}>Later</button>
          </div>
        )}
      </div>
      <input ref={fileInputRef} type="file" accept=".xlsx,.xls,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet,application/vnd.ms-excel" hidden onChange={handleImport} />
      <input ref={projectImportInputRef} type="file" accept=".db,.sqlite,.sqlite3,.zip,application/zip,.xlsx,.xls,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet,application/vnd.ms-excel" hidden onChange={handleImportProject} />
      <input ref={resultImportInputRef} type="file" accept=".zip,application/zip,.xlsx,.xls,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet,application/vnd.ms-excel" hidden multiple onChange={handleImportResultXlsx} />
      <input ref={csvFolderImportInputRef} type="file" accept=".zip,application/zip" hidden onChange={handleImportCsvFolder} />
      <input ref={netcdfImportInputRef} type="file" accept=".nc" hidden onChange={handleImportNetcdf} />
      <input ref={hdf5ImportInputRef} type="file" accept=".h5,.hdf5" hidden onChange={handleImportHdf5} />
      <input ref={flowImportInputRef} type="file" accept=".json,.flow.json,application/json" hidden onChange={(e) => { void handleImportFlow(e); }} />

      <TopBar
        views={views}
        tutorialButtons={<><ResumeTutorialButton training={training} tab={tab} setTab={setTab} /><TourButton /></>}
        runningMenu={(
          <RunningMenu
            jobs={activeQueueJobs}
            companies={companyRuns.runs}
            onCancel={handleCancelQueueItem}
            onCompaniesChanged={() => void companyRuns.refresh()}
            onOpenQueue={() => openItem('queue')}
          />
        )}
        filename={filename}
        status={status}
        runMeta={displayResults?.runMeta}
        validateResult={validateResult}
        pluginCount={frontendPlugins.installed.length}
        sendingModel={modelPushesInFlight > 0}
        onClear={() => void handleClearModel()}
        onClearCache={() => void handleClearCache()}
        onAction={(action) => { if (action === 'masterModel') setMasterDialogOpen(true); }}
        onRun={() => openRunBox()}
      />

      <div className="workspace-body">
        <div className="workspace-main">

          <FunctionPage views={views} sections={sections}>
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
              onOpenRunSetup={() => openRunBox({ dryRun: false })}
              onOpenConstraintsWorkspace={() => openItem('constraints')}
              onSessionSync={handleSessionSync}
              onSessionReload={refreshStaticFromSession}
              onApplyConversion={handleApplyConversion}
              onOpenComposites={settings.showExperimental ? (plantId) => { setCompositeFocus(plantId ?? null); setTab('Composites'); } : undefined}
              discountRate={settings.discountRate ?? SETTINGS_DEFAULTS.discountRate}
              requestedStep={guide?.stops[guide.index]?.buildStep ?? null}
              snapshotWeight={snapshotWeight}
              onSnapshotWeightChange={setSnapshotWeight}
              onSetWeightingsFromSpacing={handleSetWeightingsFromSpacing}
              onGenerateSnapshots={handleGenerateSnapshots}
            />
          )}

          {tab === 'Model' && (
            <ModelView
              model={model}
              bounds={bounds}
              busIndex={busIndex}
              onApplyPlantChange={handleApplyPlantChange}
              onEditComposite={settings.showExperimental ? setCompositePopup : undefined}
              onOpenComposite={settings.showExperimental ? (plantId) => { setCompositeFocus(plantId ?? null); setTab('Composites'); } : undefined}
              onUpdateRow={updateRowValue}
              onAddRow={addRow}
              onDeleteRow={deleteRow}
              onAddColumn={addColumn}
              onDeleteColumn={deleteColumn}
              onRenameColumn={renameColumn}
              onClearTable={clearSheet}
              onImportTsSheet={handleImportTsSheet}
              onTsSheetChanged={refreshSeriesCounts}
              onSessionSync={handleSessionSync}
              onSessionReload={refreshStaticFromSession}
              onBulkPaste={bulkPaste}
              modelIssues={modelIssues}
              jumpTo={jumpTo}
              currencySymbol={settings.currencySymbol}
              dateFormat={settings.dateFormat}
              seriesSheetCounts={sessionSeriesCounts}
              {...files}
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

          {tab === 'Data' && (
            <DataView
              onApplyFragment={handleApplyImportedFragment}
              model={model}
              onSessionSync={handleSessionSync}
              onSessionReload={refreshStaticFromSession}
              onSetWeightingsFromSpacing={handleSetWeightingsFromSpacing}
            />
          )}

          {tab === 'Forge' && <ForgeView {...forge} />}

          {tab === 'Analytics' && (
            <AnalyticsView
              analyticsSubTab={analyticsSubTab}
              onAnalyticsSubTabChange={setAnalyticsSubTab}
              validateResult={validateResult}
              modelIssues={modelIssues}
              onValidate={() => openRunBox({ dryRun: true })}
              onRun={() => openRunBox({ dryRun: false })}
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

          {tab === 'PhysicalRisk' && (
            <PhysicalRiskView
              currencySymbol={settings.currencySymbol}
              subTab={physicalRiskSubTab}
              onSubTabChange={setPhysicalRiskSubTab}
            />
          )}

          {tab === 'Siting' && (
            <SitingView
              model={model}
              bounds={bounds}
              onSyncModel={handleSessionSync}
              onModelChanged={refreshStaticFromSession}
              expansionResults={displayResults?.expansionResults ?? null}
              currencySymbol={settings.currencySymbol}
              discountRate={settings.discountRate ?? SETTINGS_DEFAULTS.discountRate}
              runName={activeRunName}
              period={selectedPeriod}
            />
          )}

          {compositePopup && (
            <CompositeEditModal
              model={model}
              plantId={compositePopup}
              discountRate={settings.discountRate ?? SETTINGS_DEFAULTS.discountRate}
              onApply={handleApplyPlantChange}
              onClose={() => setCompositePopup(null)}
              onOpenInComposites={(plantId) => { setCompositeFocus(plantId); setTab('Composites'); }}
            />
          )}

          <CompositesTabs
            tab={tab}
            model={model}
            discountRate={settings.discountRate ?? SETTINGS_DEFAULTS.discountRate}
            currencySymbol={settings.currencySymbol}
            onApplyPlantChange={handleApplyPlantChange}
            focusPlantId={compositeFocus}
            onFocusHandled={() => setCompositeFocus(null)}
            focusBus={compositeBus}
            onBusHandled={() => setCompositeBus(null)}
          />

          {tab === 'ControlPanel' && <ControlPanelView />}

          {tab === 'Chain' && (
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

          {tab === 'MarketSim' && <MarketSimView {...market} />}

          {tab === 'Flow' && (
            <FlowView
              onModelReload={reloadSessionModel}
              onQueueChanged={refreshQueue}
            />
          )}

          {tab === 'History' && (
            <HistoryTab
              subTab={historySubTab}
              onSubTabChange={setHistorySubTab}
              storedRuns={storedRuns}
              openRun={openRun}
              onSessionChanged={reloadSessionModel}
            />
          )}

          {tab === 'Plugins' && (
            <PluginsView
              host={frontendPlugins}
              model={model}
              onBackendModelBuilt={handleBackendModelBuilt}
              onReplaceModel={(next) => resetForNewModel(next)}
              onMergeSheets={handleMergeSheets}
              customDsl={customDsl}
              onCustomDslChange={setCustomDsl}
              results={displayResults}
            />
          )}

          {activeExternalModule && (
            <ExternalModuleHost key={activeExternalModule.manifest.id} module={activeExternalModule} />
          )}

          {tab === 'Reporting' && <ReportingView />}

          {tab === 'Training' && (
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
              // The banner confirms first.
              onClearModel={clearModel}
              onLoadExample={(id) => handleLoadExample(id, { stayOnTab: true })}
            />
          )}
          </FunctionPage>
        </div>
      </div>

      {/* ── Run dialog ── */}
      <RunDialog
        box={runBox}
        conditions={{
          activeScenarioLabel: activeScenario?.label ?? null,
          activeConstraintCount: constraints.filter((row) => row.enabled).length,
          snapshotStart,
          snapshotEnd,
          ...withBlocks({ pathwayConfig, rollingConfig, samplingConfig }, runBox.list?.options ?? {}),
        }}
        resolution={workbookResolution(model.snapshots)}
        onApplyResolution={handleApplyResolution}
        onOpenItem={openItem}
        onRun={(start) => void handleRunModel(start)}
        onQueueNext={(start) => void handleRunModel(start, true)}
        onAddScenario={(start) => void handleAddScenarioFromConsole(start).then((added) => { if (added) closeRunBox(); })}
        onExportLp={(start) => void handleExportLp(start)}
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

      {/* Guided tour: offers itself on first run, driven by training/tour/steps.ts. */}
      <TourHost
        ctx={{
          tab, hasModel: hasNetwork(model), runDialogOpen: runBox.open, runConditionsOpen: runBox.open && runBox.page === 'conditions',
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
    </ExperimentalSwitch.Provider>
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
