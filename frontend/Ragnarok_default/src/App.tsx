import { Fragment, useCallback, useState } from 'react';
import 'leaflet/dist/leaflet.css';
import 'react-calendar/dist/Calendar.css';
import { useClearModel } from 'app/session/useClearModel';
import { useModelLoad } from 'app/session/useModelLoad';
import { useOutsideChanges } from 'app/session/useOutsideChanges';
import { useSessionRestore } from 'app/session/useSessionRestore';
import { useWorkingModel } from 'app/session/useWorkingModel';
import { reloadPage } from 'app/project_settings/logic/reload';
import { ExperimentalSwitch, useTellServer } from 'app/project_settings/ExperimentalSwitch';
import { HiddenPlaceBanner } from 'app/project_settings/ExperimentalBanner';
import { useSettings } from 'app/project_settings/useSettings';
import { CompositeEditModal } from 'app/composites/CompositeEditModal';
import { useComposites } from 'app/composites/useComposites';
import { useModelFacts } from 'app/session/useModelFacts';
import { useSheetEdits } from 'app/session/useSheetEdits';
import { useShownRun } from 'app/runs/useShownRun';
import { normalizeRollingConfig } from 'app/run_settings/logic/rolling';
import { normalizeSamplingConfig } from 'app/run_settings/logic/sampling';
import { useTimeAxisActions } from 'app/session/useTimeAxisActions';
import { FUNCTIONS, placeOf } from 'app/shell/tabs/registry';
import { useConfigSheets } from 'app/run_settings/useConfigSheets';
import { useModelRestore } from 'app/run_settings/useModelRestore';
import { useRunControls } from 'app/run_settings/useRunControls';
import { useScenarios } from 'app/run_settings/useScenarios';
import { useStoredRuns } from 'app/runs/useStoredRuns';
import { DialogProvider } from 'app/components/Dialog';
import { ToastProvider, useToast } from 'app/components/Toast';
import { ErrorBoundary } from 'app/shell/ErrorBoundary';
import { ExternalModuleHost } from 'app/shell/tabs/external/ExternalModuleHost';
import { FunctionPage } from 'app/shell/FunctionPage';
import { allOf, optional, use } from 'app/register/register';
import type { AppParts } from 'app/shell/tabs/appParts';
import type { SectionProps } from 'app/shell/tabs/sectionProps';
import { TopBar } from 'app/shell/TopBar';
import { IN_CASE } from 'app/place/session';
import { useCaseFrame } from 'app/place/useCaseFrame';
import { useLeaveGuard } from 'app/shell/useLeaveGuard';
import { useViews } from 'app/shell/useViews';
import { openPageOf } from 'app/shell/tabs/savedPlace';
import { flushAppState } from 'app/project_settings/logic/appState';
import type { WorkspaceTab } from 'app/types';
import { getNewRowDefaults, SETTINGS_DEFAULTS } from 'app/constants';

// What the app cannot run without: the runs and the files.
const useRunBox = use('queue.useRunBox');
const useRunQueue = use('queue.useRunQueue');
const useRunSubmit = use('queue.useRunSubmit');
const useCompanyRuns = use('queue.useCompanyRuns');
const useOpenRun = use('history.useOpenRun');
const useProjectFiles = use('files.useProjectFiles');
const useWorkbookFile = use('files.useWorkbookFile');
const usePypsaFiles = use('files.usePypsaFiles');
// What only the views of a function, or a button that is then absent, need.
const useWorkingModelIssues = optional('check.useWorkingModelIssues');
const useTraining = optional('training.useTraining');
const useImportedFragments = optional('data.useImportedFragments');
const useForgeActions = optional('forge.useForgeActions');
const useFlowFile = optional('flow.useFlowFile');
const useFrontendPlugins = optional('plugins.useFrontendPlugins');
const usePluginModelActions = optional('plugins.usePluginModelActions');
const usePluginStorageNotice = optional('plugins.usePluginStorageNotice');

/** The buttons, dialogs and inputs that functions have whichever view is open. */
const PIECES = allOf('appPieces').sort((a, b) => a.order - b.order);
const NO_ISSUES: AppParts['modelIssues'] = [];

function AppInner() {
  const { showToast } = useToast();
  const [settings, updateSettings] = useSettings();
  const [status, setStatus] = useState('Ready. Open a workbook or import a project.');
  const views = useViews(settings.showExperimental);
  useTellServer(settings.showExperimental);
  const { tab, setTab, externalModules, activeExternalModule, openItem, openFunction } = views;
  const workingModel = useWorkingModel({ settings, tab });
  const { model, setModel, requestStaticResync, modelPushesInFlight, handleSessionSync } = workingModel;
  const runControls = useRunControls({ settings, updateSettings });
  const {
    maxSnapshots, snapshotStart, setSnapshotStart, snapshotEnd, setSnapshotEnd, snapshotWeight, setSnapshotWeight, constraints, setConstraints,
    carbonPrice, setCarbonPrice, forceLp, setForceLp, dryRun, setDryRun, pathwayConfig, setPathwayConfig, rollingConfig, setRollingConfig,
    samplingConfig, setSamplingConfig, customDsl, setCustomDsl, modes, modeChanges, ownerColumn, setOwnerColumn, carbonPriceSchedule,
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
  const scenarios = useScenarios({ settings, runControls, setStatus });
  const {
    scenarioCatalog, setScenarioCatalog, activeScenario, scenarioDirty, filename, handleSelectScenario, handleDuplicateScenario,
    handleUpdateActiveScenarioFromCurrent, handleDeleteScenario, handleRenameScenario, handleScenarioNotesChange, handleAddScenarioFromConsole,
  } = scenarios;
  const shownRun = useShownRun({ settings, workingModel, runControls });
  const { setAnalyticsSubTab, results, validateResult, displayResults } = shownRun;
  const restore = useModelRestore({ settings, runControls, scenarios, shownRun });
  const modelLoad = useModelLoad({ settings, workingModel, restore });
  const { reloadSessionModel, refreshStaticFromSession } = modelLoad;
  const { settingsPendingReload, setSettingsPendingReload } = useOutsideChanges({ restore, modelLoad });
  useConfigSheets({ workingModel, runControls, scenarios });
  useSessionRestore({ workingModel, restore, modelLoad, setStatus });
  const facts = useModelFacts({ workingModel, runControls });
  const { carbonCheck, merchantOwners, modelCarriers, modelBuses } = facts;
  const { modelIssues = NO_ISSUES } = useWorkingModelIssues({ workingModel });
  const importedFragments = useImportedFragments({ workingModel, setStatus, setTab });
  const composites = useComposites({ workingModel, setStatus });
  const { setCompositeFocus, setCompositeBus, compositePopup, setCompositePopup, handleApplyConversion, handleApplyPlantChange } = composites;
  const edits = useSheetEdits({ settings, workingModel, composites, setStatus });
  const { updateRowValue, editRows, addRow, deleteRow, reorderRow } = edits;
  const storedRuns = useStoredRuns({ tab, shownRun, setStatus });
  const { backendRuns } = storedRuns;
  const openRun = useOpenRun({ settings, updateSettings, workingModel, runControls, scenarios, shownRun, modelLoad, storedRuns, setStatus, setTab });
  const runQueue = useRunQueue({ settings, updateSettings, workingModel, runControls, modelLoad, storedRuns, setTab, setStatus });
  const {
    queueJobs, queueConcurrency, queueCpuCount, handleSetQueueConcurrency, handleCancelQueueItem, handleRerunQueueItem,
    handleImportQueueItem, handleDeleteQueueItem,
  } = runQueue;
  const companyRuns = useCompanyRuns(Math.max(500, (settings.queuePollSeconds ?? SETTINGS_DEFAULTS.queuePollSeconds) * 1000));
  const runSubmit = useRunSubmit({
    settings, workingModel, runControls, scenarios, shownRun, runQueue, setStatus, closeRunBox, onCompaniesStarted: () => void companyRuns.refresh(),
    onFlowStarted: () => openItem('Flow'),
  });
  const { batchBusy, handleRunBatch } = runSubmit;
  const workbookFile = useWorkbookFile({ settings, workingModel, scenarios, modelLoad, runSubmit, setStatus });
  const projectFiles = useProjectFiles({
    settings, workingModel, runControls, scenarios, shownRun, modelLoad, storedRuns, openRun, runSubmit, setStatus, setTab,
  });
  const pypsaFiles = usePypsaFiles({ settings, workingModel, runControls, scenarios, shownRun, modelLoad, storedRuns, openRun, setStatus, setTab });
  const flowFile = useFlowFile({ setStatus, setTab, onModelReload: reloadSessionModel });
  const {
    handleClusterPreview, handleClusterApply, handleTemporalPreview, handleTemporalApply, handleScaleCarrierCapacity, handleQueryEditPreview,
    handleQueryEditApply, handleRetargetSnapshots, handleForecastSnapshots, handleDriverForecast, handleEvDemand, handleReplaceModel,
    handleAttachHydroInflow, handleApplySeasonalRating, handleAttachRenewableProfiles,
  } = useForgeActions({ workingModel, runControls, shownRun, modelLoad });
  const timeAxis = useTimeAxisActions({ workingModel, runControls, scenarios, shownRun, modelLoad });
  const { handleApplyResolution, handleSetWeightingsFromSpacing, handleMakeNonCyclic } = timeAxis;
  const { clearModel, handleClearModel, handleClearCache } = useClearModel({ modelLoad, setFileHandle: workbookFile.setFileHandle, setStatus });
  useCaseFrame({ workingModel, tab, openFunction });
  useLeaveGuard({ workingModel, hasJobs: queueJobs.length > 0 });
  usePluginStorageNotice();
  const pluginActions = usePluginModelActions({ workingModel, scenarios, modelLoad, setTab });

  /** The dialog that is open over the view, by the id its function gave it. */
  const [dialog, setDialog] = useState<string | null>(null);
  const [jumpTo, setJumpTo] = useState<{ sheet: string; rowIndex: number } | null>(null);
  const openRow = (sheet: string, rowIndex: number) => { setTab('Model'); setJumpTo({ sheet, rowIndex }); };
  const openComposites = (plantId?: string) => { setCompositeFocus(plantId ?? null); setTab('Composites'); };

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
    onOpen: workbookFile.handleOpenWorkbook,
    onSave: workbookFile.saveWorkbook,
    onSaveAs: workbookFile.saveAsWorkbook,
    onImportProject: () => projectFiles.projectImportInputRef.current?.click(),
    onExportProject: projectFiles.handleExportProject,
    onExportProjectFile: () => { void projectFiles.handleExportProjectFile(); },
    onOpenMasterModel: FUNCTIONS.some((f) => f.action === 'masterModel') ? () => setDialog('masterModel') : undefined,
    onImportCsvFolder: () => pypsaFiles.csvFolderImportInputRef.current?.click(),
    onExportCsvFolder: pypsaFiles.handleExportCsvFolder,
    onImportNetcdf: () => pypsaFiles.netcdfImportInputRef.current?.click(),
    onExportNetcdf: pypsaFiles.handleExportNetcdf,
    onImportHdf5: () => pypsaFiles.hdf5ImportInputRef.current?.click(),
    onExportHdf5: pypsaFiles.handleExportHdf5,
    onOpenPypsaIo: () => pypsaFiles.setPypsaIoOpen(true),
    onImportFlow: flowFile.handleImportFlow && (() => flowFile.flowImportInputRef?.current?.click()),
    onExportFlow: flowFile.handleExportFlow && (() => { void flowFile.handleExportFlow?.(false); }),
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
    ...modes,
    ...modeChanges,
    procurementResult: results?.procurement ?? null,
    onAddOnBus: (sheet, bus) => {
      const rowIndex = (model[sheet] ?? []).length;
      void editRows(sheet, [{ op: 'addRow', values: { ...getNewRowDefaults(sheet), bus } }]);
      openRow(sheet, rowIndex);
    },
    onBuildOnBus: (view, bus) => { setCompositeBus(bus); setTab(view as WorkspaceTab); },
    onApplyConversion: handleApplyConversion,
    modelCarriers,
    modelBuses,
    merchantOwners,
    ownerColumn,
    onOwnerColumnChange: setOwnerColumn,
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
  const app: AppParts = {
    views, menus: FUNCTIONS, sections, settings, updateSettings, workingModel, modelLoad, facts, edits, timeAxis, modelIssues, clearModel, composites,
    openComposites: settings.showExperimental ? openComposites : undefined, jumpTo, openRow, runControls, scenarios, shownRun, storedRuns, openRun,
    runQueue, runSubmit, runBox, companyRuns, projectFiles, workbookFile, pypsaFiles, training, importedFragments, flowFile, plugins: frontendPlugins,
    pluginActions, dialog, setDialog, showToast,
  };
  const pieces = (place: 'bar' | 'over') => PIECES.filter((p) => p.place === place).map((p) => <Fragment key={p.id}>{p.render(app)}</Fragment>);

  return (
    <ExperimentalSwitch.Provider value={settings.showExperimental}>
    <div className="studio-shell">
      {/* The frame of a case shows the page alone: what is around it is of the project. */}
      {!IN_CASE && <div className="app-banners">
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
      </div>}

      {!IN_CASE && <TopBar
        views={views}
        pieces={pieces('bar')}
        filename={filename}
        status={status}
        runMeta={displayResults?.runMeta}
        validateResult={validateResult}
        pluginCount={frontendPlugins.installed?.length ?? 0}
        sendingModel={modelPushesInFlight > 0}
        onClear={() => void handleClearModel()}
        onClearCache={() => void handleClearCache()}
        onAction={setDialog}
        onRun={() => openRunBox()}
      />}

      <div className="workspace-body">
        <div className="workspace-main">

          <FunctionPage app={app}>
            {compositePopup && (
              <CompositeEditModal
                model={model}
                plantId={compositePopup}
                discountRate={settings.discountRate ?? SETTINGS_DEFAULTS.discountRate}
                onApply={handleApplyPlantChange}
                onClose={() => setCompositePopup(null)}
                onOpenInComposites={openComposites}
              />
            )}
            {activeExternalModule && (
              <ExternalModuleHost key={activeExternalModule.manifest.id} module={activeExternalModule} />
            )}
          </FunctionPage>
        </div>
      </div>

      {pieces('over')}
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
