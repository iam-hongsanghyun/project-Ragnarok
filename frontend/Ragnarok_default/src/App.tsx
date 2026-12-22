import React, { ChangeEvent, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useSettings } from 'features/core/settings/useSettings';
import 'leaflet/dist/leaflet.css';
import 'react-calendar/dist/Calendar.css';

import {
  AnalyticsFocus,
  BrowserFileHandle,
  ChartSectionConfig,
  ConstraintSpec,
  CustomConstraint,
  GridRow,
  PathwayConfig,
  RollingHorizonConfig,
  SamplingConfig,
  StochasticConfig,
  SecurityConstrainedConfig,
  ReserveConfig,
  OutageMcConfig,
  CorrelatedSamplingConfig,
  RampConfig,
  ElccConfig,
  ConvergenceConfig,
  LmpDecompositionConfig,
  MarketSimConfig,
  PowerFlowConfig,
  ContingencyConfig,
  MgaConfig,
  MerchantConfig,
  BidStrategyConfig,
  AssetSwapConfig,
  EssConfig,
  PpaConfig,
  DemandResponseConfig,
  FinanceConfig,
  CarbonPriceScheduleEntry,
  CarbonScheduleProfile,
  Primitive,
  BackendRunMeta,
  RunResults,
  ScenarioCatalog,
  ScenarioPreset,
  SheetName,
  TimeSeriesRow,
  TimeSeriesSeries,
  TsSheetName,
  WorkbookModel,
  WorkspaceTab,
  AnalyticsSubTab,
  QueueJob,
  ProjectLoadResponse,
} from 'lib/types';
import { isEmbedded, listenForShowRequests } from 'shell/embedHost';
import { useSessionSync } from 'shared/hooks/useSessionSync';
import { adoptProjectAppState, disarmAppStateCapture, STORAGE_ERROR_EVENT, withoutAppStateSheet } from 'features/core/settings/logic/appState';
import { isAppLeaving, reloadPage } from 'features/core/settings/logic/reload';
import { readLimit } from 'features/core/settings/logic/limits';
import { SERVER_CHANGED_EVENT, subscribeAppStateChanges, subscribeServerChanges } from 'features/core/events/sessionEvents';
import { useServerChange } from 'shared/hooks/useServerChange';
import { API_BASE, DEFAULT_CONSTRAINTS, getDefaultRowForSheet, getNewRowDefaults, RUN_WINDOW, SHEETS } from 'lib/constants';
import { canonicalizeOutputSeries, canonicalizeTemporalRows, createEmptyWorkbook, needsCostBasisMigration, normalizeInputDatesToIso, parseWorkbook, SCHEMA_SHEET } from 'lib/workbook/workbook';
import { formatCostBasisMigration } from 'features/core/settings/logic/costBasisMigration';
import { mergeWorkbookFragmentRemote } from 'lib/workbook/mergeFragment';
import { applyPlantChange, type PlantChange } from 'features/model/plants/logic/plants';
import { previewDetach } from 'features/model/plants/api';
import { exportAndDownloadLp } from 'features/run/options/api/optimise';
import type { WorkbookFragment } from 'features/model/importers/api/databases';
import { getBounds, getBusIndex, carrierColor, numberValue, orderByCarrierRows, setCarrierColorOverrides, snapshotMaxFromWorkbook, stringValue } from 'lib/utils/helpers';
import { filenameForScenario, scenarioFilename } from 'lib/utils/scenarioFilename';
import { usePersistedState } from 'shared/hooks/usePersistedState';
import { RagnarokLogo } from 'shared/components/RagnarokLogo';
import { emptyAssetDetails, normalizeSeriesPoint, statisticsForPeriod } from 'features/studies/results/logic/analytics';
import { defaultPathwayConfig, getDefaultSelectedPeriod, readPathwayConfigFromModel, samePathwayConfig, writePathwayConfigToModel } from 'features/studies/results/logic/pathway';
import { defaultRollingConfig, normalizeRollingConfig, readRollingConfigFromModel, sameRollingConfig, writeRollingConfigToModel } from 'features/studies/results/logic/rolling';
import { defaultSamplingConfig, normalizeSamplingConfig, readSamplingConfigFromModel, sameSamplingConfig, writeSamplingConfigToModel } from 'features/studies/results/logic/sampling';
import {
  generatorCarriers,
  readCustomDslFromModel,
  sameConstraintSet,
  unresolvedCarrierConstraints,
  writeCustomDslToModel,
} from 'features/modules/constraints/logic/custom';
import { dslToSpecs, parseConstraintDsl } from 'features/modules/constraints/logic/dsl';
import { buildScenarioPreset, defaultScenarioCatalog, readScenarioCatalogFromModel, sameScenarioCatalog, writeScenarioCatalogToModel } from 'features/run/scenarios/logic/scenarios';
import { buildRunPayload } from 'features/run/scenarios/logic/buildRunPayload';
import { readCarbonLibraryFromModel, writeCarbonLibraryToModel, sameCarbonLibrary } from 'features/run/scenarios/logic/carbonLibrary';
import { nameFromControls, windowOfControls, saveSessionControls, loadSessionControls, clearSession, clearSessionModelOnly } from 'features/core/session/logic/sessionStore';
import { postSeasonalRating } from 'features/model/forge/api/seasonalRating';
import { postTemporalCluster, type TemporalOptions, type TemporalResult } from 'features/model/forge/api/temporal';
import { resampleOffset, strideNotice, workbookResolution } from 'features/studies/results/logic/resolution';
import { ADOPTION_SETTLE_MS, mayPushStaticResync, sessionHasModel } from 'features/core/session/api/sessionAdoption';
import type { CostBasisMigration } from 'features/core/session/api/session';
import { acknowledgeCostBasisMigration, clearSessionModel, putSessionModel, putStaticModel, getSessionFullModel, getSessionMeta, getSheetPage, isSeriesSheet, patchSheet, seriesSheetCounts, DEFAULT_SESSION_ID } from 'features/core/session/api/session';
import type { SessionSheetMeta } from 'features/core/session/api/session';
import type { ClusterResult } from 'features/model/forge/logic/transforms';
import { forgeQueryApply, forgeQueryPreview } from 'features/model/forge/api/forge';
import type { QueryEditRequest } from 'features/model/forge/logic/queryEdit';
import type { SheetEditOp } from 'features/core/session/api/session';
import { fetchRunOutputSeriesWindows } from 'features/run/store/api';
import { fetchRunAssetKind, fetchRunPeriod, type AssetKind } from 'features/studies/results/api/resultsDerived';
import { useAsync } from 'shared/hooks/useAsync';
import { loadExample } from 'features/model/project_file/api';
import { buildStarterPack } from 'features/model/importers/api/starterPacks';
import { RunDialog } from 'features/run/queue/RunDialog';
import { MasterModelDialog } from 'features/model/master/MasterModelDialog';
import { PypsaIoDialog } from 'features/model/pypsa_io/PypsaIoDialog';
import { EXPORT_ENDPOINT, type PypsaExportKind } from 'features/model/pypsa_io/api';
import type { DeriveReport } from 'features/model/master/api';
import { SettingsView } from 'features/core/settings/SettingsView';
import { SettingProblemsBanner } from 'features/core/settings/SettingProblems';
import { refreshSettingProblems } from 'features/core/settings/logic/settingProblems';
import { useSettingProblemsSync } from 'features/core/settings/useSettingProblems';
import { PluginsView } from 'features/core/extensions/PluginsView';
import { ModelView } from 'features/model/workbook/ModelView';
import { HistoryView } from 'features/run/store/HistoryView';
import { JournalView } from 'features/core/journal/JournalView';
import { QueueView } from 'features/run/queue/QueueView';
import { ViewPaneHeader } from './shared/components/primitives';
import { BuildView } from 'features/model/workbook/build/BuildView';
import { DataView } from 'features/model/importers/DataView';
import { WelcomeView } from 'shell/WelcomeView';
import { ForgeView } from 'features/model/forge/ForgeView';
import { AnalyticsView } from 'features/studies/results/AnalyticsView';
import { PhysicalRiskView, PhysicalRiskSubTab } from 'features/risk/physical_risk/PhysicalRiskView';
import { SitingView } from 'features/risk/siting/SitingView';
import { ScreeningView } from 'features/risk/screening/ScreeningView';
import type { SitingHandoff } from 'features/risk/screening/logic/screening';
import { CompositesView } from 'features/model/plants/CompositesView';
import { ControlPanelView } from 'features/modules/control_panel/ControlPanelView';
import { ChainView } from 'features/run/chain/ChainView';
import { CompositeEditModal } from 'features/model/plants/CompositeEditModal';
import { ReportingView } from 'features/studies/reporting/ReportingView';
import { TrainingView } from 'features/core/training/TrainingView';
import { SpotlightOverlay } from 'features/core/training/SpotlightOverlay';
import { TourHost } from 'features/core/training/tour/TourHost';
import { hasNetwork } from 'features/core/training/tour/engine';
import { TourButton } from 'features/core/training/tour/TourButton';
import type { Spotlight, TutorialProgress } from 'features/core/training/logic/types';
import { findTutorial, positionInModule, resumeTarget } from 'features/core/training/logic/catalog';
import {
  clearGuideStop,
  emptyProgress,
  guideStopFor,
  resolveCurrentStepId,
  setGuideStop,
} from 'features/core/training/logic/progress';
import { ActivityBar } from 'shell/ActivityBar';
import { isTabModule, parseEnabledModules, TAB_MODULES } from 'shell/tabs/registry';
import { useExternalModules } from 'shell/tabs/external/useExternalModules';
import { ExternalModuleHost } from 'shell/tabs/external/ExternalModuleHost';
import { useModelIssues, sessionSeriesIssues } from 'features/model/model_check/useModelIssues';
import { useFrontendPlugins } from 'features/core/extensions/frontendPlugins';
import { ToastProvider, useToast } from './shared/components/Toast';
import { DialogProvider, useDialog } from './shared/components/Dialog';
import { ErrorBoundary } from './shared/components/ErrorBoundary';

/**
 * Strip every trailing project/data extension from a filename so export names
 * never double up (e.g. a re-imported `case.xlsx.xlsx` → `case`). Repeats so
 * stacked extensions collapse; falls back to `ragnarok` when nothing remains.
 */
function projectBaseName(filename: string): string {
  const base = filename.replace(/(\.(xlsx|xls|nc|h5|hdf5|zip))+$/i, '').trim();
  return base || 'ragnarok';
}

/**
 * Drop the heavy time-series sheets from a model so the browser holds only the
 * small static/topology sheets. The series live in the backend session and are
 * paged into the grid on demand. Keeps `snapshots` (the time axis) and all
 * static/config sheets.
 *
 * Starts from an empty workbook so EVERY standard component sheet is always
 * present as an array — a backend-rehydrated model only carries the sheets the
 * session actually had, and consumers like MapPane do `model.lines.map(...)`
 * assuming the sheet exists.
 */
function stripSeriesSheets(model: WorkbookModel): WorkbookModel {
  const out: WorkbookModel = createEmptyWorkbook();
  // The empty workbook is stamped as current; a model that carries no stamp (an OLD workbook the
  // server has not migrated yet) must not inherit one.
  if (!(model as Record<string, unknown>)[SCHEMA_SHEET]) delete (out as Record<string, unknown>)[SCHEMA_SHEET];
  for (const [sheet, rows] of Object.entries(model)) {
    (out as Record<string, unknown>)[sheet] = isSeriesSheet(sheet) ? [] : rows;
  }
  return out;
}

const XLSX_MEDIA_TYPE = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet';

/** Tabs that are neither built-in modules nor external ones — always valid. */
const KNOWN_CORE_TABS: ReadonlySet<string> = new Set([
  'Welcome', 'Build', 'Model', 'Market', 'Settings', 'Analytics', 'History', 'Plugins',
]);

/**
 * Deep link: `?view=model` (any case) opens that left-bar view on load. Matches
 * a tab id case-insensitively; an unknown id yields 'Welcome' (and the bounce
 * effect in App also rejects disabled/unknown tabs). Navigation only: nothing
 * here clears or reloads the session's model.
 */
function initialTabFromUrl(): WorkspaceTab {
  const raw = new URLSearchParams(window.location.search).get('view')?.trim();
  if (!raw) return 'Welcome';
  const lower = raw.toLowerCase();
  const core = Array.from(KNOWN_CORE_TABS).find((t) => t.toLowerCase() === lower);
  if (core) return core;
  // Module tabs (Data, Forge, Siting, ...) match case-insensitively too; an
  // external module's id is not known yet at first render, so it passes through
  // as typed (the guard effect below sends an unknown id to Welcome).
  const module = TAB_MODULES.find((m) => m.id.toLowerCase() === lower);
  return module ? module.id : raw;
}

/**
 * Fill a browser model's MISSING time-series sheets from the session's copy.
 *
 * The mirror of the backend's `_model_with_session_series`, for the one export
 * that has to be assembled client-side (the PyPSA CSV folder). Static sheets
 * and any series the browser DOES hold are left untouched, so unsaved edits win.
 */
function withSessionSeries(model: WorkbookModel, stored: WorkbookModel | null): WorkbookModel {
  if (!stored) return model;
  const out: WorkbookModel = { ...model };
  for (const [sheet, rows] of Object.entries(stored)) {
    if (!isSeriesSheet(sheet) || !Array.isArray(rows) || rows.length === 0) continue;
    const held = (out as Record<string, unknown>)[sheet];
    if (!Array.isArray(held) || held.length === 0) {
      (out as Record<string, unknown>)[sheet] = rows;
    }
  }
  return out;
}

/** Hand bytes to the browser as a download (the no-File-System-Access path). */
function downloadBytes(bytes: ArrayBuffer, filename: string, mediaType: string): void {
  const url = URL.createObjectURL(new Blob([bytes], { type: mediaType }));
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
}

/** Total rows across component sheets (ignoring RAGNAROK_* metadata sheets), so
 *  a workbook that parsed but carried no components can be reported as an empty
 *  import instead of a silent success. */
/** Workbook sheets that hold each focusable asset type (per-asset details come from the server). */
const ASSET_SHEETS_OF_FOCUS: Record<string, string[]> = {
  generator: ['generators'],
  bus: ['buses'],
  storageUnit: ['storage_units'],
  store: ['stores'],
  branch: ['lines', 'links', 'transformers'],
  process: ['processes'],
  shuntImpedance: ['shunt_impedances'],
};

function countComponentRows(model: WorkbookModel): number {
  let total = 0;
  for (const [sheet, rows] of Object.entries(model)) {
    if (sheet.startsWith('RAGNAROK_') || !Array.isArray(rows)) continue;
    total += rows.length;
  }
  return total;
}

function AppInner() {
  const { showToast } = useToast();
  const { alert: alertDialog, confirm: confirmDialog, prompt: promptDialog } = useDialog();
  const [model, setModel] = useState<WorkbookModel>(() => createEmptyWorkbook());
  // Cell-level undo/redo. Each entry is a full (immutable) model snapshot;
  // since every mutation already builds a fresh object this is cheap to retain.
  const undoStack = useRef<WorkbookModel[]>([]);
  const redoStack = useRef<WorkbookModel[]>([]);
  // ── Static edits → backend (the session is the source of truth) ───────────
  // Cell/row edits on static sheets map 1:1 to precise PATCH ops — row-level
  // SQL writes, exactly like the temporal sheets. Structural changes that have
  // no op equivalent (column add/delete/rename, clear, reorder, undo/redo)
  // bump `staticResyncTick` → ONE static-merge resync (effect lives below,
  // after prepareModelForBackend). The React model stays only as a small read
  // cache for the map/Forge/validation views — never the truth.
  const modelRef = useRef<WorkbookModel>(model);
  modelRef.current = model;
  const [staticResyncTick, setStaticResyncTick] = useState(0);
  // The boot check of the session (adopt its model, or find it empty) finished, and the
  // resync counter at the moment its model was adopted. A resync requested before that
  // came from the empty default model and must never reach a session that has a model.
  const [sessionBootChecked, setSessionBootChecked] = useState(false);
  const adoptedAtTickRef = useRef(0);
  const staticResyncTickRef = useRef(0);
  staticResyncTickRef.current = staticResyncTick;
  const requestStaticResync = useCallback(() => setStaticResyncTick((t) => t + 1), []);
  const pushStaticOps = useCallback(
    (sheet: SheetName, ops: SheetEditOp[]) => {
      // On any failure (e.g. the sheet has no session table yet) fall back to a
      // full static merge so the backend can never silently drift from the UI.
      void patchSheet(String(sheet), ops).catch(() => requestStaticResync());
    },
    [requestStaticResync],
  );

  // Loading a model (open / import / example / restore / session refresh) REPLACES
  // the working model, so nothing before it may be undone: Ctrl+Z would write the
  // previous model's rows into the new model's session. Loads therefore clear the
  // history instead of pushing onto it.
  const clearHistory = useCallback(() => {
    undoStack.current = [];
    redoStack.current = [];
  }, []);

  // Full-model pushes (one per load). They used to be fire-and-forget: a failed
  // push left the editor showing a model the backend never received, and a Run
  // clicked right after a load raced the upload. Track them so failures surface,
  // the Run button stays disabled while one is in flight, and a run waits for
  // (and checks) the latest one.
  const [modelPushesInFlight, setModelPushesInFlight] = useState(0);
  const modelPushRef = useRef<Promise<boolean>>(Promise.resolve(true));
  // Set once any load path ran, so the slow boot rehydrate never overwrites a
  // model the user opened while it was still fetching.
  const userLoadedRef = useRef(false);
  const trackModelPush = useCallback((push: Promise<unknown>): Promise<boolean> => {
    setModelPushesInFlight((n) => n + 1);
    const tracked = push
      .then(() => true)
      .catch((error: unknown) => {
        const msg = error instanceof Error ? error.message : 'unknown error';
        showToast(
          `The model could not be sent to the backend session (${msg}). `
          + 'A run would use stale data - reopen the file or retry the load.',
          'error',
        );
        return false;
      })
      .then((ok) => {
        setModelPushesInFlight((n) => Math.max(0, n - 1));
        return ok;
      });
    modelPushRef.current = tracked;
    return tracked;
  }, [showToast]);

  // Each entry retains the model object as it was before an edit, so on big time-series sheets these add up:
  // the user can limit the depth (Settings > Limits > Undo steps on the screen; blank = all).
  const pushHistory = useCallback(() => {
    undoStack.current.push(model);
    const cap = readLimit('limitUndoSteps');
    if (cap !== null && undoStack.current.length > cap) undoStack.current.splice(0, undoStack.current.length - cap);
    redoStack.current = [];
  }, [model]);
  const undo = useCallback(() => {
    const prev = undoStack.current.pop();
    if (!prev) return;
    redoStack.current.push(model);
    setModel(prev);
    requestStaticResync(); // mirror reverted → re-merge it into the session
  }, [model, requestStaticResync]);
  const redo = useCallback(() => {
    const next = redoStack.current.pop();
    if (!next) return;
    undoStack.current.push(model);
    setModel(next);
    requestStaticResync();
  }, [model, requestStaticResync]);
  // The workspace tab is part of the project's saved state. A URL carrying
  // `?view=<tab id>` (host embedding) wins over the stored tab, see initialTabFromUrl.
  const [tab, setTab] = usePersistedState<WorkspaceTab>(
    'ui:app:tab',
    'Welcome',
    new URLSearchParams(window.location.search).get('view')?.trim() ? initialTabFromUrl() : undefined,
  );
  /** A composite the Build map asked to open in the Composites tab. */
  const [compositeFocus, setCompositeFocus] = useState<string | null>(null);
  /** A composite whose edit form is open in a popup over the current tab. */
  const [compositePopup, setCompositePopup] = useState<string | null>(null);
  // Training walkthrough. Lives here, not in TrainingView, so a walkthrough can
  // switch views and keep running — TrainingView unmounts the moment it does.
  // `stepId` ties the walkthrough to the tutorial step it belongs to, so the
  // stop reached can be persisted and resumed after the learner closes it to do
  // the work.
  const [guide, setGuide] = useState<{ stops: Spotlight[]; index: number; stepId?: string } | null>(null);
  const startGuide = useCallback((stops: Spotlight[], stepId?: string, startIndex = 0) => {
    if (stops.length > 0) setGuide({ stops, index: Math.min(Math.max(startIndex, 0), stops.length - 1), stepId });
  }, []);
  // Put the app where the current walkthrough stop needs it. Navigation only —
  // switching a view and opening a dialog. Values and runs stay the learner's.
  // `dryRun` is deliberately untouched: a step may be telling them to toggle it.
  useEffect(() => {
    const stop = guide?.stops[guide.index];
    if (!stop) return;
    if (stop.tab) setTab(stop.tab);
    if (stop.runDialog === 'open') setRunDialogOpen(true);
    else if (stop.runDialog === 'closed') setRunDialogOpen(false);
  }, [guide, setTab]);
  // Training state lives here, not in TrainingView: a learner spends most of a
  // tutorial in OTHER views doing the work, and the top bar has to offer a way
  // back the whole time. TrainingView is unmounted for most of that.
  const [trainingActiveId, setTrainingActiveId] = usePersistedState<string | null>('ragnarok:training:active', null);
  const [trainingProgress, setTrainingProgress] = usePersistedState<Record<string, TutorialProgress>>('ragnarok:training:progress', {});
  // The module open in the Training view. Persisted for the same reason: the
  // view unmounts while the learner does a step, and returning must reopen it.
  const [trainingSection, setTrainingSection] = usePersistedState<string | null>('ragnarok:training:section', null);
  const activeTutorial = findTutorial(trainingActiveId);
  // A stored id the catalog no longer defines would strand the learner: no chip,
  // and the Training view falls back to the picker with no explanation. Clear it.
  useEffect(() => {
    if (trainingActiveId && !findTutorial(trainingActiveId)) setTrainingActiveId(null);
  }, [trainingActiveId, setTrainingActiveId]);
  // Counted within the module, like the runner's "Step 3 of 10".
  const activeTutorialPosition = activeTutorial
    ? positionInModule(
      activeTutorial,
      resolveCurrentStepId(activeTutorial, trainingProgress[activeTutorial.id] ?? emptyProgress()),
    )
    : null;
  // Persist the stop a tutorial walkthrough reaches, so closing it to do the
  // work does not lose the stage — "Back to tutorial" resumes right there.
  useEffect(() => {
    if (!guide?.stepId || !activeTutorial) return;
    const current = trainingProgress[activeTutorial.id] ?? emptyProgress();
    if (guideStopFor(current, guide.stepId) === guide.index) return;
    setTrainingProgress({
      ...trainingProgress,
      [activeTutorial.id]: setGuideStop(current, guide.stepId, guide.index),
    });
    // trainingProgress is read, not a trigger — only the walkthrough moving matters.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [guide]);
  // A finished walkthrough should not "resume" — completion forgets the stage.
  const completeGuide = useCallback(() => {
    if (guide?.stepId && activeTutorial) {
      const current = trainingProgress[activeTutorial.id] ?? emptyProgress();
      setTrainingProgress({ ...trainingProgress, [activeTutorial.id]: clearGuideStop(current, guide.stepId) });
    }
    setGuide(null);
  }, [guide, activeTutorial, trainingProgress, setTrainingProgress]);
  // Cross-tab navigation from the Decisions launcher: the launcher lives in the
  // Post-analysis tab but some workflows (asset swap, ESS) live in Market & Policy.
  // Seed the destination tab's persisted section, then switch tab — SettingsView
  // remounts (keyed by variant) and reads the seeded section on mount.
  const handleSettingsNavigate = useCallback((section: string) => {
    const marketSections = new Set(['assetSwap', 'ess', 'carbon', 'constraints', 'constraintsAdvanced']);
    const analysisSections = new Set(['decisions', 'procurement', 'company', 'merchant', 'bidding', 'ppa']);
    const dest: WorkspaceTab = marketSections.has(section) ? 'Market' : analysisSections.has(section) ? 'PostAnalysis' : 'Settings';
    const key = dest === 'Market' ? 'ui:market-section' : dest === 'PostAnalysis' ? 'ui:analysis-section' : 'ui:settings-section';
    try { window.localStorage.setItem(key, JSON.stringify(section)); } catch { /* ignore */ }
    setTab(dest);
  }, [setTab]);
  // An embedding host (Bifrost's Ragnarok tab) asking us to show something. The
  // agent can then point at the map instead of describing where to look. The
  // listener validates origin and whitelists the tab; `select` is data the view
  // interprets, never a selector or a URL. See shell/embedHost.
  useEffect(() => {
    if (!isEmbedded()) return undefined;
    return listenForShowRequests(({ tab: dest, select, view }) => {
      if (select) {
        // Seeded the same way handleSettingsNavigate seeds a section: the
        // destination view reads it on mount rather than us reaching into it.
        try { window.localStorage.setItem('ui:embed-select', JSON.stringify(select)); } catch { /* ignore */ }
      }
      if (view && dest === 'Model') {
        try { window.localStorage.setItem('ui:model-subtab', JSON.stringify(view)); } catch { /* ignore */ }
      }
      setTab(dest);
    });
  }, [setTab]);

  // Ctrl/Cmd+Z / Ctrl+Y (or Shift+Z) undo-redo for model edits, only on the
  // Model/Build tabs and never while a text field is focused (so it doesn't
  // hijack native input undo).
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (tab !== 'Model' && tab !== 'Build') return;
      const el = document.activeElement as HTMLElement | null;
      if (el && (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA' || el.isContentEditable)) return;
      if (!(e.metaKey || e.ctrlKey)) return;
      const k = e.key.toLowerCase();
      if (k === 'z' && !e.shiftKey) { e.preventDefault(); undo(); }
      else if ((k === 'z' && e.shiftKey) || k === 'y') { e.preventDefault(); redo(); }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [tab, undo, redo]);
  // Persisted so the analytics sub-tab the user last viewed sticks across tab
  // navigation and reloads — never auto-yanked back to a default.
  const [analyticsSubTab, setAnalyticsSubTab] = usePersistedState<AnalyticsSubTab>('ui:analytics-subtab', 'Result');
  const [physicalRiskSubTab, setPhysicalRiskSubTab] = usePersistedState<PhysicalRiskSubTab>('ui:physical-risk-subtab', 'Assets');
  // History top-tab sub-navigation: the live run Queue, or the persisted run History.
  const [historySubTab, setHistorySubTab] = usePersistedState<'Queue' | 'History' | 'Edits'>('ui:history-subtab', 'History');
  const [results, setResults] = useState<RunResults | null>(null);
  // Topology snapshot taken at the moment `results` were produced/restored.
  // Analytics (map, asset derivation) must reflect the run that owns the
  // displayed results, not the live model the user may have since edited.
  const [resultsModel, setResultsModel] = useState<WorkbookModel | null>(null);
  const [maxSnapshots, setMaxSnapshots] = useState<number>(RUN_WINDOW.initialMaxSnapshots);
  const [snapshotStart, setSnapshotStart] = useState(RUN_WINDOW.initialSnapshotStart);
  const [snapshotEnd, setSnapshotEnd] = useState(RUN_WINDOW.defaultSnapshotEnd);
  const [snapshotWeight, setSnapshotWeight] = useState(RUN_WINDOW.defaultSnapshotWeight);
  const [constraints, setConstraints] = useState<CustomConstraint[]>(DEFAULT_CONSTRAINTS);
  const [carbonPrice, setCarbonPrice] = useState<number>(0);
  const [forceLp, setForceLp] = useState<boolean>(false);
  // Persisted so the asset the user was inspecting (system / a bus / a
  // generator …) survives tab navigation and reloads. Only the safety effect
  // below clears it — and only when that asset is genuinely absent from the
  // current results.
  const [analyticsFocus, setAnalyticsFocus] = usePersistedState<AnalyticsFocus>('ui:analytics-focus', { type: 'system' });
  const [chartSections, setChartSections] = usePersistedState<ChartSectionConfig[]>('ui:app:chart-sections', []);
  const [runDialogOpen, setRunDialogOpen] = useState(false);
  // Master-model dialog (Model toolbar → Master…): import a multi-year master
  // and derive a filtered working model from it.
  const [masterDialogOpen, setMasterDialogOpen] = useState(false);
  const [pypsaIoOpen, setPypsaIoOpen] = useState(false);
  const [dryRun, setDryRun] = usePersistedState<boolean>('ui:app:dry-run', false);
  const [backendRuns, setBackendRuns] = useState<BackendRunMeta[]>([]);
  // Temporal sheet name → row count in the backend session. Time-series sheets
  // are stripped from the in-memory model (held server-side, paged on demand),
  // so this is what makes them visible + selectable in the Model tree. Set from
  // the loaded model's own series, and refreshed from the session after a
  // backend-plugin build (which rehydrates the editor static-only).
  const [sessionSeriesCounts, setSessionSeriesCounts] = useState<Record<string, number>>({});
  // Filenames of external result imports currently being converted to History
  // entries. Importing a full-year result takes tens of seconds (parse + derive
  // analytics + build the run db), so History shows a "Converting…" placeholder
  // row per in-flight import until the real entry lands.
  const [convertingImports, setConvertingImports] = useState<string[]>([]);
  // Per-stored-run in-flight activity (run name → label like "Importing" /
  // "Exporting" / "Deleting"), so each History row shows a spinner + label while
  // an action on it is running — the way the Queue shows "Running".
  const [runActivity, setRunActivity] = useState<Record<string, string>>({});
  const setRunBusy = useCallback((name: string, label: string | null) => {
    setRunActivity((current) => {
      if (label === null) {
        if (!(name in current)) return current;
        const next = { ...current };
        delete next[name];
        return next;
      }
      return { ...current, [name]: label };
    });
  }, []);
  // Name of the backend run currently shown in the viewer — drives the
  // Comparison "active" column highlight. Set after a run completes (to the
  // newest stored meta) and when opening a stored run.
  const [activeRunName, setActiveRunName] = usePersistedState<string | null>('ui:app:active-run-name', null);
  // Per-component output series fetched on demand for the active run. The light
  // "View" bundle strips them (`outputs.series = null`); without them the
  // per-asset analytics (generator / storage / bus / branch charts and the map
  // asset-detail popups) derive empty. Cached for one run at a time; refetched
  // when `activeRunName` changes. See the hydration effect + `displayResults`.
  // Per-run cache of hydrated output series. `series[sheet]` holds the rows;
  // `ends[sheet]` records how many snapshots that sheet was fetched at, so a
  // chart whose slider extends past it triggers a longer refetch.
  const [hydratedRunSeries, setHydratedRunSeries] = useState<
    { runName: string; series: Record<string, GridRow[]>; ends: Record<string, number> } | null
  >(null);
  // Per output-series sheet, the MAX number of snapshots the displayed analytics
  // layout's per-asset charts need loaded (each chart's slider right edge).
  // Driven by the dashboard. Empty {} for system-only layouts → no hydration
  // fetch, so the common result view stays instant.
  const [neededRunWindows, setNeededRunWindows] = useState<Record<string, number>>({});
  const [pathwayConfig, setPathwayConfig] = useState<PathwayConfig>(() => defaultPathwayConfig());
  const [rollingConfig, setRollingConfig] = useState<RollingHorizonConfig>(() => defaultRollingConfig());
  const [samplingConfig, setSamplingConfig] = useState<SamplingConfig>(() => defaultSamplingConfig());
  const [customDsl, setCustomDsl] = useState<string>('');
  const [stochasticConfig, setStochasticConfig] = useState<StochasticConfig>({ enabled: false, scenarios: [] });
  const [sclopfConfig, setSclopfConfig] = useState<SecurityConstrainedConfig>({ enabled: false });
  const [reserveConfig, setReserveConfig] = useState<ReserveConfig>({ enabled: false, requirementType: 'fraction', fraction: 0.1, providers: 'all', reserveCost: 0 });
  const [outageMcConfig, setOutageMcConfig] = useState<OutageMcConfig>({ enabled: false, nMembers: 200, seed: 42, forcedOutageRate: 0.05, mttrHours: 48, includeRenewableEnsemble: false, physicalRiskUplift: false, physicalRiskSessionId: '' });
  const [correlatedSamplingConfig, setCorrelatedSamplingConfig] = useState<CorrelatedSamplingConfig>({ enabled: false, nMembers: 200, seed: 42, loadSensitivity: 0.15, renewableSensitivity: 0.3, inflowSensitivity: 0.2, loadStd: 0.05, renewableStd: 0.1, inflowStd: 0.1 });
  const [rampConfig, setRampConfig] = useState<RampConfig>({ enabled: false, rampLimitUp: 0.5, rampLimitDown: 0.5, appliesTo: 'all' });
  const [elccConfig, setElccConfig] = useState<ElccConfig>({ enabled: false, nMembers: 200, seed: 42, forcedOutageRate: 0.05, mttrHours: 48, carriers: [] });
  const [convergenceConfig, setConvergenceConfig] = useState<ConvergenceConfig>({ enabled: false, targetMetric: 'eue', tolerance: 0.05, batchSize: 50, maxMembers: 2000, seed: 42, forcedOutageRate: 0.05, mttrHours: 48, maintenanceEnabled: false, maintenanceWeeks: 3, maintenanceCarriers: [] });
  const [lmpDecompositionConfig, setLmpDecompositionConfig] = useState<LmpDecompositionConfig>({ enabled: false, referenceMode: 'load-weighted', referenceBus: '' });
  const [powerFlowConfig, setPowerFlowConfig] = useState<PowerFlowConfig>({ enabled: false, linear: false });
  const [marketSimConfig, setMarketSimConfig] = useState<MarketSimConfig>({ enabled: false, pricing: 'uniform' as const, voll: 3000, chargeQuantile: 0.25, dischargeQuantile: 0.75, clearingModel: 'singleSided' as const, demandElasticFraction: 0.2, demandWtp: 120 });
  const [contingencyConfig, setContingencyConfig] = useState<ContingencyConfig>({ enabled: false });
  const [mgaConfig, setMgaConfig] = useState<MgaConfig>({ enabled: false, slack: 0.05, carriers: [] });
  const [merchantConfig, setMerchantConfig] = useState<MerchantConfig>({ enabled: false, owner: '', priceSource: 'lmp', flatPrice: 0 });
  const [ownerColumn, setOwnerColumn] = useState<string>('owner');
  const [financeConfig, setFinanceConfig] = useState<FinanceConfig>({ gearing: 0, interestRate: 0.05, tenorYears: 15 });
  const [bidStrategyConfig, setBidStrategyConfig] = useState<BidStrategyConfig>({ enabled: false, mode: 'fixed', owner: '', markupType: 'percent', markup: 0.2, maxMarkup: 2.0, steps: 8 });
  const [assetSwapConfig, setAssetSwapConfig] = useState<AssetSwapConfig>({ enabled: false, removeFilters: [], addCarrier: '', addCapitalCost: 0, addMarginalCost: 0, replaceRatio: 1, sizeReplacement: false, addStorageMW: 0, addStorageHours: 4, addStorageCapexPerMW: 20000 });
  const [essConfig, setEssConfig] = useState<EssConfig>({ enabled: false, bus: '', maxHours: 4, capitalCostPerMW: 30000, minSizeMW: 10, maxSizeMW: 100, steps: 6, roundTripEfficiency: 0.9 });
  const [ppaConfig, setPpaConfig] = useState<PpaConfig>({ enabled: false, owner: '', volumeType: 'generation', flatMW: 0, strikePrice: 0 });
  const [demandResponseConfig, setDemandResponseConfig] = useState<DemandResponseConfig>({ enabled: false, loads: [], shiftFraction: 0.2, maxShiftHours: 4, elasticEnabled: false, elasticFraction: 0.2, wtpMax: 200 });
  const [carbonPriceSchedule, setCarbonPriceSchedule] = useState<CarbonPriceScheduleEntry[]>([]);
  const [carbonLibrary, setCarbonLibrary] = useState<CarbonScheduleProfile[]>([]);
  const [validateResult, setValidateResult] = useState<{
    valid: boolean;
    errors: string[];
    warnings: string[];
    notes: string[];
    snapshotCount: number;
    networkSummary: Record<string, number>;
  } | null>(null);
  const [status, setStatus] = useState('Ready. Open a workbook or import a project.');
  const [fileHandle, setFileHandle] = useState<BrowserFileHandle | null>(null);
  const [jumpTo, setJumpTo] = useState<{ sheet: string; rowIndex: number } | null>(null);
  // Server-side run queue. Runs are enqueued and execute up to `queueConcurrency`
  // at a time (1 = serial queue, the default); the frontend polls /api/queue,
  // shows retained queue rows in the Queue tab, and is notified when active rows
  // finish (successful runs also appear in History).
  const [queueJobs, setQueueJobs] = useState<QueueJob[]>([]);
  const [queueConcurrency, setQueueConcurrency] = useState(1);
  const [queueCpuCount, setQueueCpuCount] = useState(1);
  const seenTerminalRef = useRef<Set<string>>(new Set());
  const queueStatusRef = useRef<Map<string, QueueJob['status']>>(new Map());

  const [settings, updateSettings] = useSettings();

  // ── Tab modules (Settings → Modules) ────────────────────────────────────
  // Which MODULE tabs are on the activity bar; core tabs ignore this. Module
  // ≠ plugin — plugins live on their own (core) tab.
  const enabledModules = useMemo(
    () => parseEnabledModules(settings.enabledModules),
    [settings.enabledModules],
  );
  // External tab-modules (Settings → Modules → Add): third-party MODULES — a
  // whole tab from a user-picked directory or .zip. Distinct from plugins.
  const externalModules = useExternalModules();
  const activeExternalModule = externalModules.installed.find(
    (m) => m.enabled && m.manifest.id === tab,
  ) ?? null;
  // A disabled module's tab must be unreachable even when something navigates
  // there programmatically (a resumed walkthrough, a cross-tab link): bounce
  // to Welcome rather than render a tab the bar doesn't show. Same for an
  // external module that was removed or disabled.
  useEffect(() => {
    const knownExternal = externalModules.installed.some(
      (m) => m.enabled && m.manifest.id === tab,
    );
    if (isTabModule(tab) && !enabledModules.has(tab)) setTab('Welcome');
    else if (!isTabModule(tab) && !KNOWN_CORE_TABS.has(tab) && !knownExternal) setTab('Welcome');
  }, [tab, enabledModules, externalModules.installed, setTab]);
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
    stochasticConfig: { enabled: false, scenarios: [] },
    securityConstrainedConfig: { enabled: false },
    reserveConfig: { enabled: false, requirementType: 'fraction', fraction: 0.1, providers: 'all', reserveCost: 0 },
    outageMcConfig: { enabled: false, nMembers: 200, seed: 42, forcedOutageRate: 0.05, mttrHours: 48, includeRenewableEnsemble: false, physicalRiskUplift: false, physicalRiskSessionId: '' },
    correlatedSamplingConfig: { enabled: false, nMembers: 200, seed: 42, loadSensitivity: 0.15, renewableSensitivity: 0.3, inflowSensitivity: 0.2, loadStd: 0.05, renewableStd: 0.1, inflowStd: 0.1 },
    rampConfig: { enabled: false, rampLimitUp: 0.5, rampLimitDown: 0.5, appliesTo: 'all' },
    elccConfig: { enabled: false, nMembers: 200, seed: 42, forcedOutageRate: 0.05, mttrHours: 48, carriers: [] },
    convergenceConfig: { enabled: false, targetMetric: 'eue', tolerance: 0.05, batchSize: 50, maxMembers: 2000, seed: 42, forcedOutageRate: 0.05, mttrHours: 48, maintenanceEnabled: false, maintenanceWeeks: 3, maintenanceCarriers: [] },
    lmpDecompositionConfig: { enabled: false, referenceMode: 'load-weighted', referenceBus: '' },
    powerFlowConfig: { enabled: false, linear: false },
    marketSimConfig: { enabled: false, pricing: 'uniform' as const, voll: 3000, chargeQuantile: 0.25, dischargeQuantile: 0.75, clearingModel: 'singleSided' as const, demandElasticFraction: 0.2, demandWtp: 120 },
    contingencyConfig: { enabled: false },
    mgaConfig: { enabled: false, slack: 0.05, carriers: [] },
    merchantConfig: { enabled: false, owner: '', priceSource: 'lmp', flatPrice: 0 },
    bidStrategyConfig: { enabled: false, mode: 'fixed', owner: '', markupType: 'percent', markup: 0.2, maxMarkup: 2.0, steps: 8 },
    assetSwapConfig: { enabled: false, removeFilters: [], addCarrier: '', addCapitalCost: 0, addMarginalCost: 0, replaceRatio: 1, sizeReplacement: false, addStorageMW: 0, addStorageHours: 4, addStorageCapexPerMW: 20000 },
    essConfig: { enabled: false, bus: '', maxHours: 4, capitalCostPerMW: 30000, minSizeMW: 10, maxSizeMW: 100, steps: 6, roundTripEfficiency: 0.9 },
    ppaConfig: { enabled: false, owner: '', volumeType: 'generation', flatMW: 0, strikePrice: 0 },
    demandResponseConfig: { enabled: false, loads: [], shiftFraction: 0.2, maxShiftHours: 4, elasticEnabled: false, elasticFraction: 0.2, wtpMax: 200 },
    ownerColumn: 'owner',
    financeConfig: { gearing: 0, interestRate: 0.05, tenorYears: 15 },
    constraints: DEFAULT_CONSTRAINTS,
  }));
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
  const staticModelIssues = useModelIssues(model);
  // The browser model carries no time-series, so the series checks run against the
  // session's sheet meta (columns, row counts) - refreshed whenever the set of
  // series sheets / their row counts changes.
  const [sessionSheetMeta, setSessionSheetMeta] = useState<SessionSheetMeta[]>([]);
  useEffect(() => {
    let cancelled = false;
    void getSessionMeta()
      .then((meta) => { if (!cancelled) setSessionSheetMeta(meta.sheets ?? []); })
      .catch(() => { if (!cancelled) setSessionSheetMeta([]); });
    return () => { cancelled = true; };
  }, [sessionSeriesCounts]);
  const modelIssues = useMemo(
    () => [...staticModelIssues, ...sessionSeriesIssues(model, sessionSheetMeta)],
    [staticModelIssues, model, sessionSheetMeta],
  );

  // Topology that owns the currently displayed results: the snapshot taken at
  // run/restore time when available, else the live model (e.g. before any run).
  // A restored/imported topology can be PARTIAL — an external results file may
  // carry no `lines` / `transformers` / `stores` sheet at all, and the light
  // analytics view only ships the sheets that exist. Spread it over an empty
  // workbook so EVERY component sheet is guaranteed an array; analytics cards
  // (which already treat an empty sheet as "no components") then never hit
  // `undefined.map`. The live `model` is already full, so it passes through.
  const analyticsModel = useMemo(
    () => (resultsModel ? { ...createEmptyWorkbook(), ...resultsModel } : model),
    [resultsModel, model],
  );
  // The period shown belongs to the DISPLAYED result: the editor's selection is
  // honoured only when this result has that period, so viewing a stored run never
  // depends on (or needs to rewrite) the editor's pathway config.
  const selectedPeriod: number | null = useMemo(() => {
    const pathway = results?.pathway?.enabled ? results.pathway : null;
    if (!pathway) return null;
    const preferred = pathwayConfig.selectedPeriod ?? pathway.selectedPeriod;
    if (preferred !== null && pathway.periods.includes(preferred)) return preferred;
    return pathway.periods[0] ?? null;
  }, [results?.pathway, pathwayConfig.selectedPeriod]);

  // One investment period of a pathway run is a SERVER payload: the period's slice of
  // n.statistics (inactive assets masked, money x the period's objective weight, energy
  // summed), `GET /api/runs/{name}/period/{period}`. The browser derives nothing; it shows
  // the loading and error state of that request next to the period selector.
  const periodQuery = useAsync(
    activeRunName && selectedPeriod !== null
      ? `${activeRunName}|${selectedPeriod}|${settings.currencySymbol}`
      : null,
    () => fetchRunPeriod(activeRunName as string, selectedPeriod as number, settings.currencySymbol),
  );
  const periodStatus = useMemo(
    () => ({ period: selectedPeriod, loading: periodQuery.loading, error: periodQuery.error }),
    [selectedPeriod, periodQuery.loading, periodQuery.error],
  );

  // Per-asset detail records (`results.assetDetails`) the cards that still read them need
  // (the map's nodal prices), served by `GET /api/runs/{name}/assets`.
  // The dashboard reports which asset kinds its layout needs and how many snapshots.
  const [neededAssetKinds, setNeededAssetKinds] = useState<Partial<Record<AssetKind, number>>>({});
  const assetKindsKey = JSON.stringify(neededAssetKinds);
  const assetDetailsQuery = useAsync(
    activeRunName && Object.keys(neededAssetKinds).length > 0
      ? `${activeRunName}|${selectedPeriod ?? ''}|${settings.currencySymbol}|${assetKindsKey}`
      : null,
    async () => {
      const details = emptyAssetDetails();
      const record = details as unknown as Record<string, Record<string, unknown>>;
      for (const [kind, end] of Object.entries(neededAssetKinds) as Array<[AssetKind, number]>) {
        const items = await fetchRunAssetKind(activeRunName as string, kind, settings.currencySymbol, { period: selectedPeriod, end });
        for (const item of items) record[kind][(item as { name: string }).name] = item;
      }
      return details;
    },
  );

  const displayResults = useMemo(() => {
    if (!results) return null;
    // In the light "View" bundle the per-component output series are stripped
    // (`outputs.series === null`) and fetched back on demand. Splice in any
    // we've hydrated for THIS run (the pivot and set-point cards read them); the
    // system charts read inline aggregates and need none.
    const baseOutputs = results.outputs;
    const canHydrate =
      !!baseOutputs && !baseOutputs.series &&
      !!hydratedRunSeries && hydratedRunSeries.runName === activeRunName &&
      Object.keys(hydratedRunSeries.series).length > 0;
    const stored: RunResults = canHydrate
      ? { ...results, outputs: { ...baseOutputs!, series: hydratedRunSeries!.series } }
      : results;
    const activePathway = stored.pathway?.enabled ? stored.pathway : null;
    // A pathway run shows the SELECTED period's server payload. While it loads (or if it
    // fails) the whole-horizon payload stays on screen and the status says so; a payload
    // left over from another period is not shown under this period's label.
    const period = activePathway && periodQuery.data?.result.pathway?.selectedPeriod === selectedPeriod
      ? periodQuery.data.result
      : null;
    const base: RunResults = period
      ? { ...stored, ...period, outputs: stored.outputs, pluginAnalytics: stored.pluginAnalytics }
      : stored;
    return {
      ...base,
      assetDetails: assetDetailsQuery.data ?? emptyAssetDetails(),
      ...(activePathway ? {
        pathway: { ...(base.pathway ?? activePathway), selectedPeriod },
        statistics: statisticsForPeriod(base.statistics, selectedPeriod),
      } : {}),
    };
  }, [results, hydratedRunSeries, activeRunName, periodQuery.data, selectedPeriod, assetDetailsQuery.data]);

  // Hydrate the active run's stripped per-component output series ON DEMAND.
  // The light "View" bundle ships `outputs.series = null` to render instantly;
  // per-asset analytics need the real series. Fetch ONLY the sheets the
  // displayed dashboard needs, each at the MAX window its charts ask for
  // (`neededRunWindows`, driven by each chart's gear) — pulling + client-
  // deriving the whole bundle on every view froze the tab on large runs.
  // System-only layouts need nothing, so the common result view does zero work
  // here. Fetched sheets merge into a per-run cache; revisiting is free.
  useEffect(() => {
    const outputs = results?.outputs;
    if (!outputs || outputs.series || !activeRunName) return;
    const sheets = Object.keys(neededRunWindows);
    if (sheets.length === 0) return;
    // Per sheet, the snapshot count the layout needs loaded. Fetch a sheet only
    // when it's absent OR cached at a SHORTER window than now requested (then
    // refetch longer — the longer series covers shorter-window charts, which
    // clamp their display down to their own slider range).
    const available = new Set(outputs.seriesSheets ?? []);
    const cache = hydratedRunSeries?.runName === activeRunName ? hydratedRunSeries : null;
    const toFetch: Array<{ sheet: string; end: number }> = [];
    for (const sheet of sheets) {
      if (!available.has(sheet)) continue;
      const end = neededRunWindows[sheet];
      const cachedEnd = cache?.ends[sheet];
      if (!cache || !(sheet in cache.series) || cachedEnd === undefined || cachedEnd < end) {
        toFetch.push({ sheet, end });
      }
    }
    if (toFetch.length === 0) return;
    const runName = activeRunName;
    let cancelled = false;
    void fetchRunOutputSeriesWindows(runName, toFetch)
      .then((fetched) => {
        if (cancelled) return;
        setHydratedRunSeries((prev) => {
          const same = prev?.runName === runName ? prev : null;
          const series = { ...(same?.series ?? {}), ...fetched };
          const ends = { ...(same?.ends ?? {}) };
          for (const { sheet, end } of toFetch) if (sheet in fetched) ends[sheet] = end;
          return { runName, series, ends };
        });
      })
      .catch(() => { /* leave per-asset charts empty — system charts still render */ });
    return () => { cancelled = true; };
  }, [results, activeRunName, neededRunWindows, hydratedRunSeries]);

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

  // Apply EVERY run-mode config a scenario carries - run window, weights, carbon,
  // constraints, discount rate, pathway / rolling / sampling and all the mode
  // configs (stochastic, SCLOPF, reserve, ramp, MGA, ESS, ...). The one place a
  // scenario becomes live state: used when the user picks a scenario AND when a
  // model is loaded (so a loaded model's active scenario takes effect, instead of
  // the previous model's settings leaking into it). Presets saved before a mode
  // existed normalise to disabled. `maxSnapshots` clamps the window when given.
  const applyScenarioConfigs = useCallback((scenario: ScenarioPreset, maxSnapshotsHint?: number) => {
    if (maxSnapshotsHint !== undefined) {
      const nextEnd = Math.max(1, Math.min(maxSnapshotsHint, scenario.snapshotEnd));
      const nextStart = Math.max(0, Math.min(scenario.snapshotStart, nextEnd - 1));
      setSnapshotStart(nextStart);
      setSnapshotEnd(nextEnd);
    } else {
      setSnapshotStart(scenario.snapshotStart);
      setSnapshotEnd(scenario.snapshotEnd);
    }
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
      enableLoadShedding: scenario.enableLoadShedding,
      loadSheddingCost: scenario.loadSheddingCost,
    });
    setPathwayConfig({
      ...scenario.pathwayConfig,
      selectedPeriod: getDefaultSelectedPeriod(scenario.pathwayConfig),
    });
    setRollingConfig(normalizeRollingConfig(scenario.rollingConfig));
    // Presets saved before these modes were captured normalize to disabled —
    // applying a preset restores the FULL run configuration either way.
    setSamplingConfig(normalizeSamplingConfig(scenario.samplingConfig ?? defaultSamplingConfig()));
    setStochasticConfig(scenario.stochasticConfig ?? { enabled: false, scenarios: [] });
    setSclopfConfig(scenario.securityConstrainedConfig ?? { enabled: false });
    setReserveConfig(scenario.reserveConfig ?? { enabled: false, requirementType: 'fraction', fraction: 0.1, providers: 'all', reserveCost: 0 });
    setOutageMcConfig(scenario.outageMcConfig ?? { enabled: false, nMembers: 200, seed: 42, forcedOutageRate: 0.05, mttrHours: 48, includeRenewableEnsemble: false, physicalRiskUplift: false, physicalRiskSessionId: '' });
    setCorrelatedSamplingConfig(scenario.correlatedSamplingConfig ?? { enabled: false, nMembers: 200, seed: 42, loadSensitivity: 0.15, renewableSensitivity: 0.3, inflowSensitivity: 0.2, loadStd: 0.05, renewableStd: 0.1, inflowStd: 0.1 });
    setRampConfig(scenario.rampConfig ?? { enabled: false, rampLimitUp: 0.5, rampLimitDown: 0.5, appliesTo: 'all' });
    setElccConfig(scenario.elccConfig ?? { enabled: false, nMembers: 200, seed: 42, forcedOutageRate: 0.05, mttrHours: 48, carriers: [] });
    setConvergenceConfig(scenario.convergenceConfig ?? { enabled: false, targetMetric: 'eue', tolerance: 0.05, batchSize: 50, maxMembers: 2000, seed: 42, forcedOutageRate: 0.05, mttrHours: 48, maintenanceEnabled: false, maintenanceWeeks: 3, maintenanceCarriers: [] });
    setLmpDecompositionConfig(scenario.lmpDecompositionConfig ?? { enabled: false, referenceMode: 'load-weighted', referenceBus: '' });
    setPowerFlowConfig(scenario.powerFlowConfig ?? { enabled: false, linear: false });
    setMarketSimConfig(scenario.marketSimConfig ?? { enabled: false, pricing: 'uniform' as const, voll: 3000, chargeQuantile: 0.25, dischargeQuantile: 0.75, clearingModel: 'singleSided' as const, demandElasticFraction: 0.2, demandWtp: 120 });
    setContingencyConfig(scenario.contingencyConfig ?? { enabled: false });
    setMgaConfig(scenario.mgaConfig ?? { enabled: false, slack: 0.05, carriers: [] });
    setMerchantConfig(scenario.merchantConfig ?? { enabled: false, owner: '', priceSource: 'lmp', flatPrice: 0 });
    setBidStrategyConfig(scenario.bidStrategyConfig ?? { enabled: false, mode: 'fixed', owner: '', markupType: 'percent', markup: 0.2, maxMarkup: 2.0, steps: 8 });
    setAssetSwapConfig(scenario.assetSwapConfig ?? { enabled: false, removeFilters: [], addCarrier: '', addCapitalCost: 0, addMarginalCost: 0, replaceRatio: 1, sizeReplacement: false, addStorageMW: 0, addStorageHours: 4, addStorageCapexPerMW: 20000 });
    setEssConfig(scenario.essConfig ?? { enabled: false, bus: '', maxHours: 4, capitalCostPerMW: 30000, minSizeMW: 10, maxSizeMW: 100, steps: 6, roundTripEfficiency: 0.9 });
    setPpaConfig(scenario.ppaConfig ?? { enabled: false, owner: '', volumeType: 'generation', flatMW: 0, strikePrice: 0 });
    setDemandResponseConfig(scenario.demandResponseConfig ?? { enabled: false, loads: [], shiftFraction: 0.2, maxShiftHours: 4, elasticEnabled: false, elasticFraction: 0.2, wtpMax: 200 });
    setOwnerColumn(scenario.ownerColumn ?? 'owner');
    setFinanceConfig(scenario.financeConfig ?? { gearing: 0, interestRate: 0.05, tenorYears: 15 });
  }, [updateSettings, showToast]);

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

  /** Label of the active scenario that came in with the loaded project (it does not rename the project). */
  const loadedScenarioLabelRef = useRef<string | null>(null);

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
  }, [
    snapshotWeight,
    carbonPrice,
    carbonPriceSchedule,
    settings.dateFormat,
    settings.discountRate,
    settings.enableLoadShedding,
    settings.loadSheddingCost,
    forceLp,
    stochasticConfig,
    sclopfConfig,
    reserveConfig,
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
    setAnalyticsFocus,
    clearHistory,
    trackModelPush,
    presentCostBasisMigration,
    applyScenarioConfigs,
    setChartSections,
  ]);

  const prepareModelForBackend = useCallback((source: WorkbookModel): WorkbookModel => {
    const cloned = structuredClone(source);
    normalizeInputDatesToIso(cloned, settings.dateFormat);
    return cloned;
  }, [settings.dateFormat]);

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

  /**
   * Re-read which temporal sheets the SESSION holds, and how many rows each has.
   *
   * The browser keeps no series, so the sheet tree's temporal row counts come
   * from the session meta — and any path that rehydrates the editor static-only,
   * or writes a series sheet server-side, has to call this or the tree reports 0
   * rows for data that is really there (which is how a queue-imported model
   * looked like it had lost its profiles). One helper, so the next such path is
   * one call rather than a re-derivation someone can forget.
   */
  const refreshSeriesCounts = useCallback(async () => {
    try {
      setSessionSeriesCounts(seriesSheetCounts(await getSessionMeta()));
    } catch { /* tree just won't list series; they still solve */ }
  }, []);

  // Reload the editor after a server-side session mutation (retarget/forecast):
  // rehydrate static sheets (incl. snapshots) WITHOUT re-pushing (that would
  // clobber the server's series), and relearn the session's temporal sheets.
  const reloadSessionModel = useCallback(async () => {
    const saved = await getSessionFullModel({ staticOnly: true }).catch(() => null);
    if (saved) resetForNewModel(saved, undefined, { pushToSession: false, keepRunModes: true });
    void refreshSettingProblems();
    await refreshSeriesCounts();
  }, [resetForNewModel, refreshSeriesCounts]);

  // NOTE: there is ONE boot path for rehydrating the editor from a session that
  // already holds a model (the "Session persistence" effect below). A second
  // mount-time effect used to do the same thing and raced it, each calling
  // resetForNewModel and the loser's controls winning at random.

  // Refresh the browser's static mirror after someone ELSE edited the session (an
  // agent over MCP): swap in the new static sheets but KEEP everything the edit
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
    await refreshSeriesCounts();
  }, [settings.dateFormat, clearHistory, refreshSeriesCounts]);
  refreshFromSessionRef.current = refreshStaticFromSession;

  // Someone ELSE changed the session — an agent over MCP, or Bifrost loading a
  // conversation's project. The browser's static workbook is a mirror, and until
  // now nothing refreshed it, so the agent's five buses sat in the session while
  // the Bus grid read 0 rows. Temporal sheets hid the problem by being fetched
  // live, which made it look like a partial write rather than a stale mirror.
  // An agent (MCP set_app_state) changed the project's settings: apply them.
  // The page is not reloaded under the person's hands: the settings are taken into the browser and a Reload
  // button applies them when it suits them. The agent's work never waits on it.
  const [settingsPendingReload, setSettingsPendingReload] = useState(false);
  useEffect(() => subscribeAppStateChanges(() => {
    void adoptProjectAppState(undefined, { reload: false }).then((pending) => {
      if (pending) setSettingsPendingReload(true);
    });
  }), []);
  // Everything else on the server (tab modules, plugins, runs, the queue, module datasets, other
  // sessions): re-broadcast the backend's `server.changed` stream as a window event, which each view
  // that shows that data listens to (`useServerChange`). No reload needed for anything an agent does.
  useEffect(() => subscribeServerChanges((event) => {
    window.dispatchEvent(new CustomEvent(SERVER_CHANGED_EVENT, { detail: event }));
  }), []);

  useSettingProblemsSync();
  useSessionSync((event) => {
    void refreshSettingProblems();
    void (async () => {
      await refreshStaticFromSession();
      if (event.kind === 'model-replace') { // an import brings its own name
        const name = (await getSessionMeta().catch(() => null))?.filename;
        if (name) setFilename(name);
      }
      const what = event.summary || event.kind || 'the model';
      showToast(`Reloaded — ${event.actor === 'agent' ? 'the agent' : 'another client'} changed ${what}`, 'info');
    })();
  });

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

  // Server-side visible actions (model-check fixes, Forge clean-ups) read the SESSION workbook: push the browser's working
  // model first, and pull the session back after the server wrote sheets (reloadSessionModel).
  const handleSessionSync = useCallback(
    async () => { await putStaticModel(prepareModelForBackend(model)); },
    [model, prepareModelForBackend],
  );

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

  const [filename, setFilename] = useState('ragnarok_case.xlsx');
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
  // The `{scenario, options}` an export carries — built by the SAME pure builder
  // a run uses, from a snapshot of the live controls. The exported workbook's
  // RAGNAROK_Constraints / _Settings / _RunState sheets are written from these,
  // and a re-import reads the run window back out of `options`, so an export
  // that omits them re-opens with no constraints and a 0-snapshot window.
  const buildExportBody = useCallback(() => buildRunPayload(
    captureCurrentScenario(),
    {
      scenarioLabel: activeScenario?.label ?? null,
      filename,
      dateFormat: settings.dateFormat,
      solverThreads: settings.solverThreads,
      solverType: settings.solverType,
      solveAcceptance: settings.solveAcceptance,
      objectiveAutoScale: settings.objectiveAutoScale,
      advancedSolve: settings.advancedSolve,
      backend: settings.backend,
      currencySymbol: settings.currencySymbol,
    },
    dslToSpecs(customDsl),
  ), [captureCurrentScenario, customDsl, activeScenario, filename, settings]);

  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const projectImportInputRef = useRef<HTMLInputElement | null>(null);
  const resultImportInputRef = useRef<HTMLInputElement | null>(null);

  // No workbook is auto-loaded — the user must explicitly Open a file or
  // Import Project. This avoids surprising the user with someone else's data
  // and keeps assumptions out of the empty starting state.

  useEffect(() => {
    setCarrierColorOverrides(model.carriers ?? []);
  }, [model.carriers]);

  // Config writes land in RAGNAROK_* model sheets; when one actually changes,
  // request a static-merge resync so the backend session (the source of truth)
  // carries the new config too — not just the in-memory mirror.
  useEffect(() => {
    setModel((current) => {
      const next = writePathwayConfigToModel(current, pathwayConfig);
      if (samePathwayConfig(readPathwayConfigFromModel(current), pathwayConfig)) return current;
      requestStaticResync();
      return next;
    });
  }, [pathwayConfig, requestStaticResync]);

  useEffect(() => {
    setModel((current) => {
      const next = writeRollingConfigToModel(current, rollingConfig);
      if (sameRollingConfig(readRollingConfigFromModel(current), rollingConfig)) return current;
      requestStaticResync();
      return next;
    });
  }, [rollingConfig, requestStaticResync]);

  useEffect(() => {
    setModel((current) => {
      const next = writeSamplingConfigToModel(current, samplingConfig);
      if (sameSamplingConfig(readSamplingConfigFromModel(current), samplingConfig)) return current;
      requestStaticResync();
      return next;
    });
  }, [samplingConfig, requestStaticResync]);

  useEffect(() => {
    setModel((current) => {
      if (readCustomDslFromModel(current) === customDsl) return current;
      requestStaticResync();
      return writeCustomDslToModel(current, customDsl);
    });
  }, [customDsl, requestStaticResync]);

  useEffect(() => {
    setModel((current) => {
      const next = writeScenarioCatalogToModel(current, scenarioCatalog);
      if (sameScenarioCatalog(readScenarioCatalogFromModel(current), scenarioCatalog)) return current;
      requestStaticResync();
      return next;
    });
  }, [scenarioCatalog, requestStaticResync]);

  // Persist the carbon-schedule library into its model sheet (travels with export).
  useEffect(() => {
    setModel((current) => {
      const next = writeCarbonLibraryToModel(current, carbonLibrary);
      if (sameCarbonLibrary(readCarbonLibraryFromModel(current), carbonLibrary)) return current;
      requestStaticResync();
      return next;
    });
  }, [carbonLibrary, requestStaticResync]);

  // ── Session persistence (IndexedDB) ─────────────────────────────────────
  // Restore the last working session on load, then auto-save it as it changes,
  // so a plain reload remembers everything (model + carbon library + scenarios
  // + run controls). Only the Clear button wipes it.
  const sessionRestoredRef = useRef(false);
  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        // Controls (small) still come from IndexedDB; the heavy model is
        // rehydrated from the backend session (the source of truth) instead.
        // Use the controls-only loader so we never deserialise a stale heavy
        // model record from IndexedDB on boot.
        const controls = await loadSessionControls();
        // Rehydrate only the small static sheets; series stay in the backend and
        // are paged into the grid on demand (keeps boot light).
        const savedModel = await getSessionFullModel({ staticOnly: true }).catch(() => null);
        const hasRows = sessionHasModel(savedModel);
        // `userLoadedRef`: the user opened a model while this was still fetching —
        // theirs wins, the rehydrate must not replace it.
        if (!cancelled && !userLoadedRef.current && savedModel && hasRows) {
          // Already in the session — don't push it straight back, and drop the resyncs the
          // default empty model asked for before this point (they would wipe it).
          adoptedAtTickRef.current = staticResyncTickRef.current;
          // The name the project itself was saved under (run controls carried over from another project
          // must not rename it), else the run controls'.
          const bootName = (await getSessionMeta().catch(() => null))?.filename
            || nameFromControls(controls, DEFAULT_SESSION_ID);
          resetForNewModel(savedModel, bootName, { pushToSession: false });
          // Static rehydrate drops series; learn them from the session meta so
          // the Model tree lists the temporal sheets (paged into the grid on
          // demand) instead of hiding them.
          let sessionFilename: string | undefined;
          try {
            const sessionMeta = await getSessionMeta();
            sessionFilename = sessionMeta?.filename;
            if (!cancelled) setSessionSeriesCounts(seriesSheetCounts(sessionMeta));
            if (!cancelled) void presentCostBasisMigration(sessionMeta?.costBasisMigration);
          } catch { /* tree just won't list series until next load */ }
          if (controls) {
            setCarbonPrice(controls.carbonPrice);
            setCarbonPriceSchedule((controls.carbonPriceSchedule ?? []).map((r) => ({ ...r })));
            setSnapshotWeight(controls.snapshotWeight);
            // The run window belongs to the model it was set on. When the
            // session holds a DIFFERENT model — an example loaded from another
            // tab, an agent replacing the project — restoring the old window
            // silently solves a prefix of the new one: loading a six-hour
            // example after a three-hour one ran three hours and reported it as
            // a complete answer. resetForNewModel has already opened the window
            // to the new model's full range, so in that case leave it alone.
            const windowIsForThisModel =
              sessionFilename && controls.filename
                ? sessionFilename === controls.filename
                : (controls.sessionId ?? DEFAULT_SESSION_ID) === DEFAULT_SESSION_ID;
            if (windowIsForThisModel) {
              // The persisted scenario carries EVERY run-mode config (stochastic,
              // SCLOPF, reserve, ramp, MGA, ESS, ...), which the fields below do
              // not. Apply it first; the explicit fields then win where they overlap.
              const modelSnapshots = snapshotMaxFromWorkbook(savedModel.snapshots);
              const runWindow = windowOfControls(controls, modelSnapshots);
              if (controls.scenario) applyScenarioConfigs({ ...controls.scenario, ...runWindow }, modelSnapshots);
              setSnapshotStart(runWindow.snapshotStart);
              setSnapshotEnd(runWindow.snapshotEnd);
            }
            setForceLp(controls.forceLp);
            if (typeof controls.dryRun === 'boolean') setDryRun(controls.dryRun);
            if (controls.constraints) setConstraints(controls.constraints);
            // Re-apply the last live rolling/pathway AFTER resetForNewModel, so a
            // restored scenario's defaults can't quietly flip them back.
            if (controls.rollingConfig) setRollingConfig(normalizeRollingConfig(controls.rollingConfig));
            if (controls.samplingConfig) setSamplingConfig(normalizeSamplingConfig(controls.samplingConfig));
            if (controls.pathwayConfig) setPathwayConfig(controls.pathwayConfig);
          }
          // The adoption makes effects write config sheets back into the mirror, and those ask
          // for a resync too. Let them run, then count them as adopted: the session already
          // holds this model, and a stale mirror pushed over a shared session loses its edits.
          await new Promise<void>((resolve) => { window.setTimeout(resolve, ADOPTION_SETTLE_MS); });
          adoptedAtTickRef.current = staticResyncTickRef.current;
          setStatus('Restored your last session.');
          // Transient: clear the boot notice after a few seconds so it doesn't
          // sit in the topbar forever (the next real action sets its own status).
          window.setTimeout(() => { if (!cancelled) setStatus(''); }, 6000);
        }
      } finally {
        if (!cancelled) {
          sessionRestoredRef.current = true;
          setSessionBootChecked(true);
        }
      }
    })();
    return () => { cancelled = true; };
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  // NOTE: the heavy model is NO LONGER mirrored into the browser's IndexedDB.
  // Repeatedly structured-cloning a full-year, multi-region workbook on every
  // edit was a prime driver of the multi-GB heap. The backend session is now the
  // source of truth (mirrored on load via resetForNewModel and before every run);
  // the editor rehydrates from it on boot. Only the small run controls persist
  // client-side below.

  // Persist the lightweight run controls separately — cheap, so a shorter debounce.
  useEffect(() => {
    if (!sessionRestoredRef.current) return undefined;
    const id = window.setTimeout(() => {
      void saveSessionControls({
        sessionId: DEFAULT_SESSION_ID, filename, carbonPrice, carbonPriceSchedule,
        snapshotStart, snapshotEnd, snapshotWeight, forceLp, dryRun,
        constraints, rollingConfig, samplingConfig, pathwayConfig,
        scenario: captureCurrentScenario(),
        savedAt: Date.now(),
      });
    }, 400);
    return () => window.clearTimeout(id);
    // captureCurrentScenario changes with every live control, run-mode configs
    // included, so any of them re-persists.
  }, [filename, carbonPrice, carbonPriceSchedule, snapshotStart, snapshotEnd, snapshotWeight, forceLp, dryRun, constraints, rollingConfig, samplingConfig, pathwayConfig, captureCurrentScenario]);

  // Structural static-model changes (column ops, clear, reorder, undo/redo)
  // have no row-op equivalent — they request ONE static-merge resync here.
  // Cell/row edits never come through this path (they PATCH precise ops).
  useEffect(() => {
    if (!mayPushStaticResync({ tick: staticResyncTick, bootChecked: sessionBootChecked, adoptedAtTick: adoptedAtTickRef.current })) {
      return undefined;
    }
    const id = window.setTimeout(() => {
      void trackModelPush(putStaticModel(prepareModelForBackend(modelRef.current)));
    }, 300);
    return () => window.clearTimeout(id);
  }, [staticResyncTick, sessionBootChecked, prepareModelForBackend, trackModelPush]);

  // Run history lives entirely on the backend (the single source of truth) —
  // see `refreshBackendRuns` / `backendRuns` below. There is no browser-side
  // history store anymore.

  const bounds = useMemo(() => getBounds(model), [model.buses]);  // eslint-disable-line react-hooks/exhaustive-deps
  const busIndex = useMemo(() => getBusIndex(model), [model.buses]);  // eslint-disable-line react-hooks/exhaustive-deps
  // Carbon-readiness of the current model: how many generators use an emitting
  // carrier (co2_emissions > 0). Drives the "Apply to model" pre-check — a
  // carbon price has no effect without emitting generators.
  const carbonCheck = useMemo(() => {
    const carriers = model.carriers ?? [];
    const co2 = new Map<string, number>();
    let hasCo2Column = false;
    for (const c of carriers) {
      if ('co2_emissions' in c) hasCo2Column = true;
      const name = stringValue(c.name).trim();
      if (name) co2.set(name, numberValue(c.co2_emissions));
    }
    const generators = model.generators ?? [];
    let emittingGenerators = 0;
    for (const g of generators) {
      const carrier = stringValue(g.carrier).trim();
      if (carrier && (co2.get(carrier) ?? 0) > 0) emittingGenerators += 1;
    }
    return { emittingGenerators, hasCo2Column, totalGenerators: generators.length };
  }, [model.carriers, model.generators]);
  // Distinct values of the chosen owner column across generators + storage —
  // drives the merchant (price-taker) owner picker. The column is user-chosen
  // (e.g. `owner`, `Company`) and authored in the Model grid.
  const merchantOwners = useMemo(() => {
    const col = (ownerColumn || 'owner').trim() || 'owner';
    const seen: string[] = [];
    for (const row of [...(model.generators ?? []), ...(model.storage_units ?? [])]) {
      const owner = stringValue(row[col]).trim();
      if (owner && !seen.includes(owner)) seen.push(owner);
    }
    return seen;
  }, [model.generators, model.storage_units, ownerColumn]);
  // Distinct carrier names — drives the asset-swap (DW2) carrier pickers.
  const modelCarriers = useMemo(() => {
    const seen: string[] = [];
    for (const row of model.carriers ?? []) {
      const c = stringValue(row.name).trim();
      if (c && !seen.includes(c)) seen.push(c);
    }
    return seen;
  }, [model.carriers]);
  // Distinct bus names — drives the ESS (DW3) siting picker.
  const modelBuses = useMemo(() => {
    const seen: string[] = [];
    for (const row of model.buses ?? []) {
      const b = stringValue(row.name).trim();
      if (b && !seen.includes(b)) seen.push(b);
    }
    return seen;
  }, [model.buses]);
  // Map geometry for the analytics view follows the results-owning topology.
  const analyticsBounds = useMemo(() => getBounds(analyticsModel), [analyticsModel.buses]);  // eslint-disable-line react-hooks/exhaustive-deps
  const analyticsBusIndex = useMemo(() => getBusIndex(analyticsModel), [analyticsModel.buses]);  // eslint-disable-line react-hooks/exhaustive-deps

  const resultsEverLoadedRef = useRef(false);
  useEffect(() => {
    // Reset focus to 'system' when results disappear or the previously-focused
    // asset is no longer present. Guarded so we never call setState if the
    // focus is already 'system' (otherwise a new {type:'system'} object would
    // trigger an infinite re-render loop on every effect tick).
    if (displayResults) resultsEverLoadedRef.current = true;
    if (analyticsFocus.type === 'system') return;
    // Right after boot the restored focus must survive until results have had a
    // chance to load; only a loss of results loaded in this page resets it.
    if (!displayResults) {
      if (resultsEverLoadedRef.current) setAnalyticsFocus({ type: 'system' });
      return;
    }
    if (analyticsFocus.type === 'generator' && displayResults.assetDetails.generators[analyticsFocus.key]) return;
    if (analyticsFocus.type === 'bus' && displayResults.assetDetails.buses[analyticsFocus.key]) return;
    if (analyticsFocus.type === 'storageUnit' && displayResults.assetDetails.storageUnits[analyticsFocus.key]) return;
    if (analyticsFocus.type === 'store' && displayResults.assetDetails.stores[analyticsFocus.key]) return;
    if (analyticsFocus.type === 'branch' && displayResults.assetDetails.branches[analyticsFocus.key]) return;
    // A stored run serves per-asset details from the server (WA7), so a light
    // bundle (empty assetDetails) keeps the focus while the asset is in the model.
    if (activeRunName) {
      const sheets = ASSET_SHEETS_OF_FOCUS[analyticsFocus.type] ?? [];
      const focusKey = analyticsFocus.key;
      if (sheets.some((sheet) => (analyticsModel[sheet] ?? []).some((row) => stringValue(row.name) === focusKey))) return;
    }
    setAnalyticsFocus({ type: 'system' });
  }, [displayResults, analyticsFocus, setAnalyticsFocus, activeRunName, analyticsModel]);

  const applyScenarioPreset = useCallback((scenario: ScenarioPreset) => {
    setScenarioCatalog((current) => ({
      ...current,
      activeScenarioId: scenario.id,
    }));
    applyScenarioConfigs(scenario, maxSnapshots);
    setStatus(`Applied scenario: ${scenario.label}`);
    showToast(`Scenario applied: ${scenario.label}`, 'success');
  }, [applyScenarioConfigs, maxSnapshots, showToast]);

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
  }, [applyScenarioConfigs]);

  const handleImport = async (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    if (!file) return;
    try {
      const nextModel = await parseWorkbook(file);
      // A workbook with no recognizable component rows must NOT look like a
      // silent success ("import does nothing") — report it as an empty import.
      if (countComponentRows(nextModel) === 0) {
        const msg = `${file.name}: no component rows found. Expected sheets like "buses", "generators", "loads".`;
        setStatus(msg);
        showToast(msg, 'error');
        return;
      }
      normalizeInputDatesToIso(nextModel, settings.dateFormat);
      resetForNewModel(nextModel, file.name || 'ragnarok_case.xlsx');
      setFileHandle(null);
      setStatus(`Imported workbook: ${file.name} (${countComponentRows(nextModel)} rows). Analytics will populate after the next run.`);
      showToast(`Opened ${file.name}`, 'success');
    } catch (error) {
      const msg = error instanceof Error ? error.message : 'Workbook import failed.';
      setStatus(msg);
      showToast(msg, 'error');
    } finally {
      if (event.target) event.target.value = '';
    }
  };

  const handleImportProject = async (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    if (!file) return;
    // Progress feedback (mirrors the export flow): a persistent topbar status +
    // a bottom-right toast, since parsing a full-year project takes a moment.
    setStatus(`Importing ${file.name}…`);
    showToast(`Importing ${file.name} — this can take a moment for a full run.`, 'info');
    if (/\.(db|sqlite3?)$/i.test(file.name)) {
      // A project file: the server makes it the session's project (model + every setting); the editor
      // rehydrates from the session like an example, and adopting its settings reloads the page once.
      try {
        const form = new FormData();
        form.append('file', file);
        const resp = await fetch(`${API_BASE}/api/project-file?session_id=${encodeURIComponent(DEFAULT_SESSION_ID)}`, { method: 'POST', body: form });
        if (!resp.ok) throw new Error((await resp.text()) || `Open failed (HTTP ${resp.status})`);
        const savedModel = await getSessionFullModel({ staticOnly: true });
        if (!savedModel) throw new Error('The project could not be read back from the session.');
        resetForNewModel(savedModel, file.name.replace(/\.(db|sqlite3?)$/i, '.xlsx'), { pushToSession: false });
        await refreshSeriesCounts();
        setStatus(`Opened project file ${file.name}.`);
        showToast(`Project opened (${file.name})`, 'success');
      } catch (error) {
        const message = error instanceof Error ? error.message : 'Failed to open the project file.';
        setStatus(message);
        showToast(message, 'error');
      } finally {
        event.target.value = '';
      }
      return;
    }
    try {
      // Importing a project is OPENING A FILE — load its model + solved results
      // into the editor (like File→Open). It does NOT create a History entry:
      // History is an audit trail of solves + explicit result imports, not of
      // files the user opened. Re-run the loaded model to put it in History.
      // The backend parses the project (.zip / .xlsx) and returns the bundle
      // WITHOUT persisting; the heavy load-into-editor happens client-side.
      const form = new FormData();
      form.append('file', file);
      const resp = await fetch(`${API_BASE}/api/import/project/load`, { method: 'POST', body: form });
      if (!resp.ok) {
        throw new Error((await resp.text()) || `Import failed (HTTP ${resp.status})`);
      }
      const bundle = (await resp.json()) as ProjectLoadResponse;
      // A file that carries solved results is stored as a run by the server (`runName`):
      // open it exactly like History's "Import project" (model into the editor, results
      // read from the run routes), so the browser never derives a metric from the upload.
      if (bundle.runName) {
        await refreshBackendRuns();
        await handleOpenBackendRun(bundle.runName, { asProject: true, restoreConstraints: true });
        setStatus(`Imported project: ${file.name} — model loaded into the editor, results stored in History.`);
        showToast(`Project loaded (${file.name})`, 'success');
        return;
      }
      const importedModel = bundle.model;
      // Input dates land canonical (ISO) for Ragnarok-exported projects; a
      // hand-built workbook may not — normalise before loading, as the CSV /
      // netCDF import paths do.
      if (importedModel) normalizeInputDatesToIso(importedModel, settings.dateFormat);
      // Adopt the project's DSL / scenario catalogue / carbon library and its
      // active scenario's run-mode configs BEFORE the run-specific values below,
      // which are the run's own record and win where they overlap.
      if (importedModel) applyProjectConfigFromModel(importedModel);
      // No recorded window (a plain PyPSA workbook has no RunState sheet) must
      // default to the whole snapshot axis - `?? 0` made the next run solve one hour.
      const importedSnapshotCount = importedModel ? snapshotMaxFromWorkbook(importedModel.snapshots) : 1;
      const importedEnd = bundle.options?.snapshotEnd;
      handleRestoreRun(
        {
          label: bundle.filename || file.name,
          results: (bundle.result ?? {}) as RunResults,
          model: importedModel,
          carbonPrice: bundle.scenario?.carbonPrice ?? 0,
          discountRate: bundle.scenario?.discountRate,
          carbonPriceSchedule: bundle.options?.carbonPriceSchedule ?? bundle.scenario?.carbonPriceSchedule,
          snapshotStart: bundle.options?.snapshotStart ?? 0,
          snapshotEnd: typeof importedEnd === 'number' && importedEnd > 0 ? importedEnd : importedSnapshotCount,
          snapshotWeight: bundle.options?.snapshotWeight ?? 1,
        },
        { loadIntoEditor: true },
      );
      // No backing stored run — clear the active-run pin so Export Project falls
      // back to the live {model, result} path and Comparison won't highlight a
      // run that doesn't exist.
      setActiveRunName(null);
      // Restore the project's custom constraints so a re-run uses them.
      const importedConstraints = bundle.scenario?.constraints;
      if (Array.isArray(importedConstraints)) {
        setConstraints(importedConstraints);
      }
      setStatus(`Imported project: ${file.name} — loaded into the editor.`);
      showToast(`Project loaded (${file.name})`, 'success');
      // An old project's overnight capital_cost was moved to overnight_cost by the server: say what changed.
      void presentCostBasisMigration(bundle.costBasisMigration ?? undefined);
    } catch (error) {
      const msg = error instanceof Error ? error.message : 'Project import failed.';
      setStatus(msg);
      showToast(msg, 'error');
    } finally {
      if (event.target) event.target.value = '';
    }
  };

  const handleImportResultXlsx = async (event: ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(event.target.files ?? []);
    if (event.target) event.target.value = '';
    if (files.length === 0) return;
    // Show a "Converting…" placeholder per file in History immediately — the
    // backend parse + analytics derivation + db build takes tens of seconds for
    // a full-year result, and a silent wait reads as "nothing happened".
    setConvertingImports((prev) => [...prev, ...files.map((f) => f.name)]);

    // Import each result-bearing file as a persistent History entry. Accepts a
    // Ragnarok project .zip / embedded-bundle .xlsx (full model + results
    // round-trip verbatim) OR a bare results .xlsx (analytics derived from the
    // stored outputs). Unlike Import Project (which only loads into the editor),
    // this writes to the run store, so each entry is permanent. Files are
    // imported sequentially so one slow conversion can't stall the others'
    // placeholders; a per-file failure is reported but doesn't abort the batch.
    let lastImported: string | null = null;
    let ok = 0;
    for (const file of files) {
      setStatus(`Converting ${file.name}…`);
      try {
        const form = new FormData();
        form.append('file', file);
        const resp = await fetch(`${API_BASE}/api/import/result`, { method: 'POST', body: form });
        if (!resp.ok) {
          throw new Error((await resp.text()) || `Import failed (HTTP ${resp.status})`);
        }
        const { name } = (await resp.json()) as { name?: string };
        if (name) lastImported = name;
        ok += 1;
        showToast(`Result imported (${file.name})`, 'success');
      } catch (error) {
        const msg = error instanceof Error ? error.message : 'Result import failed.';
        setStatus(`${file.name}: ${msg}`);
        showToast(`${file.name}: ${msg}`, 'error');
      } finally {
        setConvertingImports((prev) => prev.filter((n) => n !== file.name));
      }
    }

    await refreshBackendRuns();
    // Open the last successfully imported run so the user lands on a result.
    if (lastImported) {
      await handleOpenBackendRun(lastImported);
      setTab('Analytics');
      setAnalyticsSubTab('Result');
    }
    if (ok > 0) {
      setStatus(
        files.length === 1
          ? `Imported result: ${files[0].name} — stored in History.`
          : `Imported ${ok} of ${files.length} results — stored in History.`,
      );
    }
  };

  // Save Project File: the session's project.db — model plus every app setting — as one file.
  const handleExportProjectFile = async () => {
    try {
      // The editor's unsynced static edits go in first, so the file is what the screen shows.
      await putStaticModel(prepareModelForBackend(model));
      const resp = await fetch(`${API_BASE}/api/project-file?session_id=${encodeURIComponent(DEFAULT_SESSION_ID)}`);
      if (!resp.ok) throw new Error((await resp.text()) || `Save failed (HTTP ${resp.status})`);
      const blob = await resp.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `${projectBaseName(filename)}.db`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
      showToast('Project file saved (.db: model + settings)', 'success');
    } catch (error) {
      showToast(error instanceof Error ? error.message : 'Failed to save the project file.', 'error');
    }
  };

  const handleExportProject = async () => {
    // Export the currently viewed run as a Ragnarok Project package (.zip): the
    // canonical JSON bundle (lossless, re-importable) + a readable xlsx. Built
    // SERVER-SIDE so the heavy build never OOMs the tab.
    //
    // When the view IS a stored run (the common case after a solve or a History
    // open), stream its package straight from the canonical bundle on disk — so
    // NOTHING is dropped and it re-imports identically. Only an unsaved,
    // never-run model falls back to POSTing the live {model, result}.
    if (activeRunName) {
      window.open(`${API_BASE}/api/runs/${encodeURIComponent(activeRunName)}/package`, '_blank');
      showToast('Project exported (.zip from stored run)', 'success');
      return;
    }
    const out = `${projectBaseName(filename)}_project.zip`;
    try {
      // `sessionId` matters: the browser holds only the static sheets, so the
      // server re-attaches this session's time-series (loads-p_set,
      // generators-p_max_pu, …) before packing — without it the zip carried the
      // topology and no profiles. scenario/options make the config sheets and
      // the run window round-trip.
      const resp = await fetch(`${API_BASE}/api/export/project`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          sessionId: DEFAULT_SESSION_ID,
          model: analyticsModel,
          result: displayResults ?? {},
          ...buildExportBody(),
        }),
      });
      if (!resp.ok) {
        const detail = await resp.text();
        throw new Error(detail || `Export failed (HTTP ${resp.status})`);
      }
      const blob = await resp.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = out;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      setTimeout(() => URL.revokeObjectURL(url), 0);
      const successMsg = displayResults?.outputs
        ? 'Project (inputs + solved outputs) exported'
        : 'Project (inputs only) exported';
      showToast(`${successMsg} → ${out}`, 'success');
    } catch (error) {
      const msg = error instanceof Error ? error.message : 'Export failed.';
      setStatus(msg);
      showToast(msg, 'error');
    }
  };


  const csvFolderImportInputRef = useRef<HTMLInputElement | null>(null);
  const netcdfImportInputRef = useRef<HTMLInputElement | null>(null);
  const hdf5ImportInputRef = useRef<HTMLInputElement | null>(null);

  async function exportViaBackend(endpoint: string, filenameOut: string, exportOptions: Record<string, unknown> = {}): Promise<void> {
    const scenarioForExport = {
      constraints: constraints.filter((c) => c.enabled),
      constraintSpecs: dslToSpecs(customDsl),
      carbonPrice,
      discountRate: settings.discountRate,
    };
    const modelForBackend = prepareModelForBackend(model);
    try {
      // `sessionId`: the posted model has no time-series (the browser holds
      // none), so the backend re-attaches this session's series before building
      // the network — otherwise the .nc / .h5 exports topology with no profiles.
      // `options` stays empty on purpose: a PyPSA-native export is the whole
      // authored case, not the windowed run.
      const resp = await fetch(`${API_BASE}${endpoint}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          sessionId: DEFAULT_SESSION_ID,
          model: modelForBackend,
          scenario: scenarioForExport,
          options: exportOptions,
        }),
      });
      if (!resp.ok) {
        const detail = await resp.text();
        throw new Error(detail || `Export failed (HTTP ${resp.status})`);
      }
      const blob = await resp.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = filenameOut;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      URL.revokeObjectURL(url);
      showToast(`Exported ${filenameOut}`, 'success');
    } catch (error) {
      const msg = error instanceof Error ? error.message : 'Export failed.';
      setStatus(msg);
      showToast(msg, 'error');
    }
  }

  async function importViaBackend(endpoint: string, file: File): Promise<void> {
    try {
      const form = new FormData();
      form.append('file', file);
      const resp = await fetch(`${API_BASE}${endpoint}`, { method: 'POST', body: form });
      if (!resp.ok) {
        const detail = await resp.text();
        throw new Error(detail || `Import failed (HTTP ${resp.status})`);
      }
      const json = (await resp.json()) as { model: WorkbookModel; runName?: string | null };
      const nextModel = json.model;
      normalizeInputDatesToIso(nextModel, settings.dateFormat);
      resetForNewModel(nextModel, file.name.replace(/\.(nc|h5|hdf5)$/i, '.xlsx'));
      // A network written after a solve carries its solution: the server stored it as a run,
      // so show it through the run routes like any solved run.
      if (json.runName) {
        await refreshBackendRuns();
        await handleOpenBackendRun(json.runName);
        setTab('Analytics');
        setAnalyticsSubTab('Result');
        setStatus(`Imported ${file.name} with its results — stored in History.`);
        showToast(`Imported ${file.name} with its results`, 'success');
        return;
      }
      setStatus(`Imported ${file.name}`);
      showToast(`Imported ${file.name}`, 'success');
    } catch (error) {
      const msg = error instanceof Error ? error.message : 'Import failed.';
      setStatus(msg);
      showToast(msg, 'error');
    }
  }

  // PyPSA I/O dialog: the importers answer the converted workbook (the session is untouched), the dialog shows what it
  // will create and calls this only after the user confirms.
  const handlePypsaIoImported = (nextModel: WorkbookModel, importedName: string) => {
    normalizeInputDatesToIso(nextModel, settings.dateFormat);
    resetForNewModel(nextModel, importedName.replace(/\.[^.]+$/, '.xlsx'));
    setActiveRunName(null);
    setStatus(`Imported ${importedName}`);
    showToast(`Imported ${importedName}`, 'success');
  };
  const handlePypsaIoExport = (kind: PypsaExportKind, exportOptions: Record<string, unknown>) =>
    exportViaBackend(EXPORT_ENDPOINT[kind], `${projectBaseName(filename)}${kind === 'pypsa-excel' ? '_pypsa.xlsx' : '_pypsa_csv.zip'}`, exportOptions);

  // Forge session-side transforms (slice, merge, written sample) return a whole model: a full replace, like clustering.
  const handleReplaceModel = useCallback(
    (next: WorkbookModel, message: string) => {
      resetForNewModel(next);
      setActiveRunName(null);
      showToast(message, 'success');
    },
    [resetForNewModel, showToast, setActiveRunName],
  );

  const handleExportNetcdf = () =>
    exportViaBackend('/api/export/netcdf', `${projectBaseName(filename)}.nc`);
  const handleExportHdf5 = () =>
    exportViaBackend('/api/export/hdf5', `${projectBaseName(filename)}.h5`);

  const handleImportNetcdf = async (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    event.target.value = '';
    if (file) await importViaBackend('/api/import/netcdf', file);
  };
  const handleImportHdf5 = async (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    event.target.value = '';
    if (file) await importViaBackend('/api/import/hdf5', file);
  };

  const handleExportCsvFolder = async () => {
    const archive = `${projectBaseName(filename)}_csv_folder`;
    try {
      const { exportModelAsCsvFolderZip } = await import('lib/workbook/csvFolder');
      // The CSV folder is assembled in the browser, and the browser's model has
      // no time-series — pull the FULL model (series included) from the session
      // first, or the zip ships component CSVs with no profile CSVs at all.
      // Static edits held only in React still win over the stored copy.
      const stored = await getSessionFullModel().catch(() => null);
      const blob = exportModelAsCsvFolderZip(withSessionSeries(model, stored), archive);
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `${archive}.zip`;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      URL.revokeObjectURL(url);
      showToast(`Exported PyPSA CSV folder to ${archive}.zip`, 'success');
    } catch (error) {
      const msg = error instanceof Error ? error.message : 'CSV folder export failed.';
      setStatus(msg);
      showToast(msg, 'error');
    }
  };

  const handleImportCsvFolder = async (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    event.target.value = '';
    if (!file) return;
    try {
      const { importCsvFolderZip } = await import('lib/workbook/csvFolder');
      const { model: nextModel, unknownFiles, importedSheets } = await importCsvFolderZip(file);
      normalizeInputDatesToIso(nextModel, settings.dateFormat);
      // Refuse an import that produced no components — the same guard Open and
      // Import Project already have. A .zip that isn't a PyPSA CSV folder
      // otherwise parsed to nothing and REPLACED the working model (and the
      // backend session) with an empty one: a silent, unrecoverable wipe.
      if (countComponentRows(nextModel) === 0) {
        const detail = unknownFiles.length
          ? ` It contains ${unknownFiles.length} file(s) that are not PyPSA component CSVs.`
          : '';
        throw new Error(
          `${file.name} has no PyPSA component data, so it was not imported —`
          + ` the current model is untouched.${detail}`
          + ' A CSV folder export contains one .csv per component sheet (buses.csv, generators.csv, …).',
        );
      }
      resetForNewModel(nextModel, file.name.replace(/\.zip$/i, '.xlsx'));
      const note = unknownFiles.length
        ? ` (${unknownFiles.length} unknown file${unknownFiles.length === 1 ? '' : 's'} skipped)`
        : '';
      setStatus(`Imported ${importedSheets.length} sheet(s) from CSV folder${note}.`);
      showToast(`Imported PyPSA CSV folder: ${importedSheets.length} sheets${note}`, 'success');
    } catch (error) {
      const msg = error instanceof Error ? error.message : 'CSV folder import failed.';
      setStatus(msg);
      showToast(msg, 'error');
    }
  };

  // ── Data view importer subsystem ───────────────────────────────────────
  // Called by DataView when the user clicks "Add to workbook" after picking
  // a database, country, and filters. Merges the fragment into the current
  // model (carriers union, name dedupe, provenance row appended).
  const handleApplyImportedFragment = useCallback(
    async (fragment: WorkbookFragment, databaseName: string, countryName: string) => {
      const seriesSheets = Object.keys(fragment.sheets).filter((sheet) => isSeriesSheet(sheet));
      // The browser mirror holds NO time-series, so merging the fragment into it
      // alone yields sheets that contain only the fragment's columns - and replacing
      // the session's sheet with that wiped every other asset's profile. Load the
      // session's current rows for each affected series sheet first and merge the
      // fragment INTO them (columns union, axis union), then write back.
      const existingSeries: Record<string, GridRow[]> = {};
      if (seriesSheets.length > 0) {
        try {
          const meta = await getSessionMeta();
          const held = new Set((meta.sheets ?? []).filter((sheet) => sheet.rowCount > 0).map((sheet) => sheet.name));
          for (const sheet of seriesSheets) {
            if (!held.has(sheet)) continue;
            existingSeries[sheet] = (await getSheetPage(sheet, { offset: 0, limit: 1_000_000 })).rows;
          }
        } catch (error) {
          const msg = error instanceof Error ? error.message : 'unknown error';
          setStatus(`Import cancelled - could not read the existing profiles: ${msg}`);
          showToast(`Import cancelled: the existing time-series could not be read (${msg}), so nothing was changed.`, 'error');
          return;
        }
      }
      // An import REPLACES parts of the model on both sides, so it is not an
      // undoable edit (undoing only the static half would desync the series).
      let merged: WorkbookModel;
      try {
        merged = await mergeWorkbookFragmentRemote({ ...modelRef.current, ...existingSeries }, fragment);
      } catch (error) {
        const msg = error instanceof Error ? error.message : 'unknown error';
        setStatus(`Import cancelled - the merge failed: ${msg}`);
        showToast(`Import cancelled: ${msg}`, 'error');
        return;
      }
      clearHistory();
      setModel(stripSeriesSheets(merged));
      requestStaticResync();
      for (const sheet of seriesSheets) {
        const rows = (merged[sheet] as GridRow[] | undefined) ?? [];
        const previous = existingSeries[sheet]?.length ?? 0;
        void patchSheet(sheet, [
          ...(previous ? [{ op: 'deleteRows' as const, rows: Array.from({ length: previous }, (_, i) => i) }] : []),
          ...rows.map((r) => ({ op: 'addRow' as const, values: r as Record<string, unknown> })),
        ]).then(() => refreshSeriesCounts()).catch((error: unknown) => {
          const msg = error instanceof Error ? error.message : 'unknown error';
          showToast(`${sheet} could not be saved to the backend session (${msg}) - a run will not see it.`, 'error');
        });
      }
      const counts = Object.entries(fragment.sheets)
        .map(([sheet, rows]) => `${rows.length} ${sheet}`)
        .join(', ');
      const note = counts ? ` (${counts})` : '';
      const msg = `Imported ${databaseName} for ${countryName}${note}`;
      setStatus(msg);
      showToast(msg, 'success');
    },
    [clearHistory, showToast, requestStaticResync, refreshSeriesCounts],
  );

  // Build → add a sector-coupling conversion technology (CCGT / electrolyser /
  // heat pump / …): merge the pure-built fragment (Link + carrier bus + carriers
  // + fuel supply) into the working model via the same path the importers use.
  const handleApplyConversion = useCallback(
    async (fragment: WorkbookFragment, label: string) => {
      let merged: WorkbookModel;
      try {
        merged = await mergeWorkbookFragmentRemote(modelRef.current, fragment);
      } catch (error) {
        const msg = error instanceof Error ? error.message : 'unknown error';
        setStatus(`Could not add ${label}: ${msg}`);
        showToast(`Could not add ${label}: ${msg}`, 'error');
        return;
      }
      pushHistory();
      setModel(merged);
      requestStaticResync();
      const counts = Object.entries(fragment.sheets)
        .map(([sheet, rows]) => `${rows.length} ${sheet}`)
        .join(', ');
      const msg = `Added ${label}${counts ? ` (${counts})` : ''}`;
      setStatus(msg);
      showToast(msg, 'success');
    },
    [pushHistory, showToast, requestStaticResync],
  );

  // Build → plants: add, edit (re-derive) or delete ONE plant. The backend returns a change set
  // (rows to remove, shared rows to release, a fragment to merge); apply it as a single undoable edit.
  const handleApplyPlantChange = useCallback(
    async (change: PlantChange, label: string) => {
      const frag = change.fragment;
      // A hydro cascade's inflow series: the browser mirror holds no time series, so the session's rows are read, changed and written back
      // (as an import does), and the step is not undoable - undoing only the static half would leave the series behind.
      const seriesSheets = Array.from(new Set([...Object.keys(change.remove ?? {}), ...Object.keys(frag?.sheets ?? {})])).filter(isSeriesSheet);
      const existingSeries: Record<string, GridRow[]> = {};
      if (seriesSheets.length > 0) {
        try {
          const held = seriesSheetCounts(await getSessionMeta());
          for (const sheet of seriesSheets) {
            if (held[sheet]) existingSeries[sheet] = (await getSheetPage(sheet, { offset: 0, limit: 1_000_000 })).rows;
          }
        } catch (error) {
          const msg = error instanceof Error ? error.message : 'unknown error';
          setStatus(`${label} failed: the time series could not be read (${msg})`);
          showToast(`${label} failed: the time series could not be read (${msg}), so nothing was changed.`, 'error');
          throw error;
        }
      }
      let next: WorkbookModel = applyPlantChange({ ...modelRef.current, ...existingSeries }, change);
      if (frag && Object.keys(frag.sheets).length > 0) {
        try {
          next = await mergeWorkbookFragmentRemote(next, frag as unknown as WorkbookFragment);
        } catch (error) {
          const msg = error instanceof Error ? error.message : 'unknown error';
          setStatus(`${label} failed: ${msg}`);
          showToast(`${label} failed: ${msg}`, 'error');
          throw error;
        }
      }
      if (seriesSheets.length > 0) {
        try {
          for (const sheet of seriesSheets) {
            const previous = existingSeries[sheet]?.length ?? 0;
            await patchSheet(sheet, [
              ...(previous ? [{ op: 'deleteRows' as const, rows: Array.from({ length: previous }, (_, i) => i) }] : []),
              ...((next[sheet] as GridRow[] | undefined) ?? []).map((r) => ({ op: 'addRow' as const, values: r as Record<string, unknown> })),
            ]);
          }
        } catch (error) {
          const msg = error instanceof Error ? error.message : 'unknown error';
          showToast(`${label} failed: the inflow series could not be saved (${msg}).`, 'error');
          throw error;
        }
        clearHistory();
        setModel(stripSeriesSheets(next));
        void refreshSeriesCounts();
      } else {
        pushHistory();
        setModel(next);
      }
      requestStaticResync();
      setStatus(label);
      showToast(label, 'success');
    },
    [pushHistory, clearHistory, showToast, requestStaticResync, refreshSeriesCounts],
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

  const handleOpenWorkbook = async () => {
    const picker = (window as any).showOpenFilePicker;
    if (!picker) {
      fileInputRef.current?.click();
      return;
    }
    try {
      const [handle] = await picker({
        // Keep the "All Files" option so the OS open panel always has a
        // non-greyed escape hatch — macOS dims type-restricted files until it
        // finishes resolving each file's UTI / Gatekeeper quarantine, which on
        // first open can leave even valid .xlsx files unselectable.
        excludeAcceptAllOption: false,
        multiple: false,
        types: [{ description: 'Excel Workbook', accept: { 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet': ['.xlsx'] } }],
      });
      const file = await handle.getFile();
      const nextModel = await parseWorkbook(file);
      if (countComponentRows(nextModel) === 0) {
        const msg = `${file.name}: no component rows found. Expected sheets like "buses", "generators", "loads".`;
        setStatus(msg);
        showToast(msg, 'error');
        return;
      }
      normalizeInputDatesToIso(nextModel, settings.dateFormat);
      resetForNewModel(nextModel, file.name || 'ragnarok_case.xlsx');
      setFileHandle(handle);
      setStatus(`Opened workbook: ${file.name} (${countComponentRows(nextModel)} rows)`);
      showToast(`Opened ${file.name}`, 'success');
    } catch (error) {
      if ((error as Error)?.name !== 'AbortError') {
        setStatus('Workbook open failed.');
        showToast('Workbook open failed.', 'error');
      }
    }
  };

  // A row a composite owns (its `plant` column) is re-derived whenever the composite is edited, so a direct edit would be lost:
  // ask first. Edit composite opens the Composites tab at that instance; Detach turns its rows into plain components.
  const guardOwnedRow = (sheet: SheetName, rowIndex: number, key: string): boolean => {
    if (sheet.startsWith('RAGNAROK') || key === 'plant') return false;
    const row = modelRef.current[sheet]?.[rowIndex];
    const owner = row ? String(row.plant ?? '').trim() : '';
    if (!owner) return false;
    void (async () => {
      const what = `Row "${String(row?.name ?? '')}" belongs to composite ${owner}, which is one asset: its rows are re-derived whenever the composite is edited, so a direct edit would be overwritten.`;
      if (enabledModules.has('Composites') && await confirmDialog(`${what} Open the composite to edit it instead?`, { confirmText: 'Edit composite' })) {
        setCompositePopup(owner);
        return;
      }
      if (await confirmDialog(`${what} Detach ${owner} instead? Its rows stay with every value as plain components, editable here, and are no longer one asset.`, { confirmText: 'Detach' })) {
        try {
          const prev = await previewDetach(owner, modelRef.current);
          await handleApplyPlantChange(prev.change, `Detached composite ${owner}`);
        } catch (error) {
          showToast(`Could not detach ${owner}: ${error instanceof Error ? error.message : 'unknown error'}`, 'error');
        }
      }
    })();
    return true;
  };

  const updateRowValue = (sheet: SheetName, rowIndex: number, key: string, value: Primitive) => {
    if (guardOwnedRow(sheet, rowIndex, key)) return;
    pushHistory();
    setModel((current) => {
      const nextRows = (current[sheet] ?? []).map((row, index) => (index === rowIndex ? { ...row, [key]: value } : row));
      return { ...current, [sheet]: nextRows };
    });
    pushStaticOps(sheet, [{ op: 'set', row: rowIndex, column: key, value }]);
  };

  // Atomic paste: grow the sheet by `extraRows` (seeded from the schema default)
  // then apply every edit, in a single state update so a multi-row Excel paste
  // lands as one undoable operation.
  const bulkPaste = (
    sheet: SheetName,
    edits: { rowIndex: number; col: string; val: Primitive }[],
    extraRows: number,
  ) => {
    if (edits.length === 0 && extraRows === 0) return;
    pushHistory();
    setModel((current) => {
      const base = current[sheet] ?? [];
      const grown = extraRows > 0
        ? [...base, ...Array.from({ length: extraRows }, () => ({ ...getDefaultRowForSheet(sheet) }))]
        : [...base];
      for (const { rowIndex, col, val } of edits) {
        if (rowIndex < 0 || rowIndex >= grown.length) continue;
        grown[rowIndex] = { ...grown[rowIndex], [col]: val };
      }
      return { ...current, [sheet]: grown };
    });
    pushStaticOps(sheet, [
      ...Array.from({ length: extraRows }, () => ({
        op: 'addRow' as const,
        values: { ...getDefaultRowForSheet(sheet) } as Record<string, unknown>,
      })),
      ...edits.map((e) => ({ op: 'set' as const, row: e.rowIndex, column: e.col, value: e.val })),
    ]);
    setStatus(`Pasted ${edits.length} cell${edits.length === 1 ? '' : 's'} into ${sheet}${extraRows > 0 ? ` (+${extraRows} rows)` : ''}.`);
  };

  const addRow = (sheet: SheetName) => {
    pushHistory();
    const defaults = getNewRowDefaults(sheet);
    setModel((current) => {
      const nextRows = [...(current[sheet] ?? []), { ...defaults }];
      return { ...current, [sheet]: nextRows };
    });
    pushStaticOps(sheet, [
      { op: 'addRow', values: { ...defaults } as Record<string, unknown> },
    ]);
    setStatus(`Added a new row to ${sheet}.`);
  };

  const deleteRow = (sheet: SheetName, rowIndex: number) => {
    pushHistory();
    setModel((current) => {
      const nextRows = current[sheet].filter((_, i) => i !== rowIndex);
      return { ...current, [sheet]: nextRows };
    });
    pushStaticOps(sheet, [{ op: 'deleteRows', rows: [rowIndex] }]);
    setStatus(`Removed row ${rowIndex + 1} from ${sheet}.`);
  };

  const reorderRow = (sheet: SheetName, fromIndex: number, toIndex: number) => {
    if (fromIndex === toIndex) return;
    pushHistory();
    setModel((current) => {
      const rows = current[sheet] ?? [];
      if (fromIndex < 0 || fromIndex >= rows.length || toIndex < 0 || toIndex >= rows.length) return current;
      const nextRows = [...rows];
      const [row] = nextRows.splice(fromIndex, 1);
      nextRows.splice(toIndex, 0, row);
      return { ...current, [sheet]: nextRows };
    });
    requestStaticResync(); // row order matters; no row-op equivalent
  };

  const addColumn = (sheet: SheetName, col: string, defaultValue: string | number | boolean) => {
    pushHistory();
    setModel((current) => {
      const nextRows = current[sheet].map((row) =>
        col in row ? row : { ...row, [col]: defaultValue },
      );
      return { ...current, [sheet]: nextRows };
    });
    requestStaticResync();
    setStatus(`Added column "${col}" to ${sheet}.`);
  };

  const deleteColumn = (sheet: SheetName, col: string) => {
    pushHistory();
    setModel((current) => {
      const nextRows = current[sheet].map((row) => {
        const { [col]: _removed, ...rest } = row as Record<string, Primitive>;
        return rest as GridRow;
      });
      return { ...current, [sheet]: nextRows };
    });
    requestStaticResync();
    setStatus(`Removed column "${col}" from ${sheet}.`);
  };

  const renameColumn = (sheet: SheetName, oldCol: string, newCol: string) => {
    if (!newCol || newCol === oldCol) return;
    pushHistory();
    setModel((current) => {
      const nextRows = current[sheet].map((row) => {
        const r = row as Record<string, Primitive>;
        if (!(oldCol in r)) return row;
        const { [oldCol]: val, ...rest } = r;
        return { ...rest, [newCol]: val } as GridRow;
      });
      return { ...current, [sheet]: nextRows };
    });
    requestStaticResync();
    setStatus(`Renamed column "${oldCol}" to "${newCol}" in ${sheet}.`);
  };

  const clearSheet = (sheet: SheetName) => {
    pushHistory();
    setModel((current) => ({ ...current, [sheet]: [] }));
    requestStaticResync(); // empties the sheet server-side too (merge writes [])
    setStatus(`Cleared all rows from ${sheet}.`);
  };

  // The subset of a fetched backend bundle that `handleRestoreRun` needs to
  // load a stored run back into the viewer. Built in `handleOpenBackendRun`.
  type RestorableRun = {
    label: string;
    results: RunResults;
    model?: WorkbookModel;
    carbonPrice: number;
    discountRate?: number;
    /** Year -> price schedule the run solved with (absent = scalar only). */
    carbonPriceSchedule?: CarbonPriceScheduleEntry[];
    snapshotStart: number;
    snapshotEnd: number;
    snapshotWeight: number;
  };

  const handleRestoreRun = (entry: RestorableRun, opts?: { loadIntoEditor?: boolean; sessionAlreadyLoaded?: boolean }) => {
    // Older persisted entries may predate canonicalisation — re-canonicalise
    // the restored outputs in place so display/derivation see ISO-`T` + leading
    // `snapshot` consistently.
    if (entry.results.outputs?.series) {
      canonicalizeOutputSeries(entry.results.outputs.series, settings.dateFormat);
    }
    setResults(entry.results);
    // Pin analytics to the topology that produced this run. Legacy entries
    // (saved before per-run topology snapshots) carry no model → fall back to
    // the live model, preserving prior behaviour.
    setResultsModel(entry.model ?? null);
    // VIEW vs IMPORT. Plain "View results" must NOT clone the run's model into
    // the live editable state: that structuredClone (a full workbook) plus the
    // pushHistory() it triggers is the dominant browser-memory sink — viewing
    // several runs stacks many independent full-model copies on the undo stack.
    // Viewing only needs `resultsModel` (set above, by reference) to pin the
    // analytics topology. The heavy load-into-editor happens solely on explicit
    // "Import project" (loadIntoEditor), which is the path for edit + re-run.
    if (entry.model && opts?.loadIntoEditor) {
      // A load, not an edit: nothing before it may be undone into the new model.
      clearHistory();
      userLoadedRef.current = true;
      // This project's settings replace the browser's once it is in the session (features/core/settings/logic).
      disarmAppStateCapture();
      const restoredModel = structuredClone(entry.model);
      setModel(withoutAppStateSheet(restoredModel));
      // The session is the source of truth and runs submit by sessionId — push
      // the FULL restored model (incl. its time-series; a static merge would
      // leave the previous model's series in place and the next run would solve
      // a chimera). SKIP when the session ALREADY holds this model server-side
      // (the History "Import project" fast path promoted it DB→session, and
      // `entry.model` here is only the static topology) — re-pushing would wipe
      // the series.
      if (!opts?.sessionAlreadyLoaded) {
        // The full model goes to the server WITH its settings sheets (RAGNAROK_AppState / RunSettings), which the
        // server folds into the project's settings; then the browser adopts them.
        void trackModelPush(putSessionModel(restoredModel, { filename: entry.label ?? '' }).then((meta) => {
          void adoptProjectAppState();
          return meta;
        }).catch((error: unknown) => {
          void adoptProjectAppState();
          throw error;
        }));
      } else {
        void adoptProjectAppState();
      }
      // Make the Model tree list the imported temporal sheets. When we pushed the
      // FULL model (project-file import) its series rows are right here, so count
      // them directly (race-free). When the session was already promoted
      // server-side (History "Import project"), `restoredModel` is static-only —
      // read the counts from the authoritative session meta instead. Without this
      // the tree showed no `*_t` sheets after a project/history import.
      if (!opts?.sessionAlreadyLoaded) {
        const counts: Record<string, number> = {};
        for (const [sheetName, rows] of Object.entries(restoredModel)) {
          if (isSeriesSheet(sheetName) && Array.isArray(rows) && rows.length > 0) counts[sheetName] = rows.length;
        }
        setSessionSeriesCounts(counts);
      } else {
        void getSessionMeta()
          .then((meta) => setSessionSeriesCounts(seriesSheetCounts(meta)))
          .catch(() => { /* tree just won't list series */ });
      }
      const snapshotMax = snapshotMaxFromWorkbook(restoredModel.snapshots);
      setMaxSnapshots(snapshotMax);
      // A stored window of 0 / missing (plain PyPSA workbook, older bundle) means
      // "no window recorded", NOT "solve zero snapshots": default to the whole axis.
      const storedEnd = entry.snapshotEnd > 0 ? Math.min(entry.snapshotEnd, snapshotMax) : snapshotMax;
      setSnapshotStart(Math.max(0, Math.min(entry.snapshotStart, storedEnd - 1)));
      setSnapshotEnd(storedEnd);
    }
    // RF5: these are the EDITOR's run settings (what the next solve uses). Plain
    // "View result" must leave them alone — the displayed result is pinned by
    // its own pathway periods above — so they are applied only
    // when the run is loaded into the editor.
    if (opts?.loadIntoEditor) {
      setSnapshotWeight(entry.snapshotWeight);
      setCarbonPrice(entry.carbonPrice);
      if (entry.discountRate !== undefined) updateSettings({ discountRate: entry.discountRate });
      setPathwayConfig((current) => entry.results.pathway?.enabled ? ({
        ...current,
        enabled: true,
        planningMode: 'pathway',
        periods: entry.results.pathway?.summaries?.map((row) => ({
          period: row.period,
          objectiveWeight: row.objectiveWeight,
          yearsWeight: row.yearsWeight,
        })) ?? current.periods,
        selectedPeriod: entry.results.pathway?.selectedPeriod ?? current.selectedPeriod,
      }) : {
        ...current,
        enabled: false,
        planningMode: 'single_period',
        selectedPeriod: null,
      });
      setRollingConfig((current) => entry.results.rolling ? normalizeRollingConfig({
        ...current,
        enabled: entry.results.rolling?.enabled ?? current.enabled,
        horizonSnapshots: entry.results.rolling?.horizonSnapshots ?? current.horizonSnapshots,
        overlapSnapshots: entry.results.rolling?.overlapSnapshots ?? current.overlapSnapshots,
        stepSnapshots: entry.results.rolling?.stepSnapshots ?? current.stepSnapshots,
      }) : {
        ...current,
        enabled: false,
      });
      if (Array.isArray(entry.carbonPriceSchedule)) {
        setCarbonPriceSchedule(entry.carbonPriceSchedule.map((row) => ({ ...row })));
      }
    }
    // Stay on whatever view/sub-tab the user is currently on — do not yank them
    // to a default Result pane. Any stale asset focus that the restored results
    // don't contain is dropped by the focus-reset effect above.
    showToast(
      opts?.loadIntoEditor ? `Imported ${entry.label} into the editor` : `Viewing ${entry.label}`,
      'success',
    );
  };

  // ── Backend-stored runs ─────────────────────────────────────────────────
  // Every successful solve is persisted server-side (the backend is the single
  // source of truth for run history). These handlers list, open, download, and
  // delete those runs; `backendRuns` powers both the History tab and Analytics
  // → Comparison.
  const runsValidatedRef = useRef(false);
  const refreshBackendRuns = useCallback(async (): Promise<BackendRunMeta[]> => {
    try {
      const resp = await fetch(`${API_BASE}/api/runs`);
      if (!resp.ok) return [];
      const data = await resp.json();
      const runs: BackendRunMeta[] = Array.isArray(data.runs) ? data.runs : [];
      setBackendRuns(runs);
      // A restored active run that no longer exists in History falls back to none
      // (checked once, on the first successful listing of this page lifetime).
      if (!runsValidatedRef.current) {
        runsValidatedRef.current = true;
        setActiveRunName((current) => (current && !runs.some((r) => r.name === current) ? null : current));
      }
      return runs;
    } catch {
      // Backend unreachable — leave the list as-is.
      return [];
    }
  }, [setActiveRunName]);

  useEffect(() => {
    void refreshBackendRuns();
  }, [refreshBackendRuns]);

  // Rename a stored run in place (History row label → input). The backend
  // renames the .db, identity, and display labels together; here we patch the
  // list with the returned meta and follow the active-run pointer so the open
  // result viewer / package download keep working under the new name.
  const handleRenameBackendRun = useCallback(async (name: string, newNameRaw: string) => {
    const newName = newNameRaw.trim();
    if (!newName || newName === name) return;
    try {
      const resp = await fetch(`${API_BASE}/api/runs/${encodeURIComponent(name)}/rename`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ newName }),
      });
      if (!resp.ok) {
        const detail = await resp.json().catch(() => null) as { detail?: string } | null;
        throw new Error(detail?.detail || `Rename failed (status ${resp.status}).`);
      }
      const meta = (await resp.json()) as BackendRunMeta;
      setBackendRuns((prev) => prev.map((m) => (m.name === name ? meta : m)));
      setActiveRunName((current) => (current === name ? meta.name : current));
      showToast(`Renamed run to ${meta.name}`, 'success');
    } catch (error) {
      showToast(error instanceof Error ? error.message : 'Rename failed.', 'error');
    }
  }, [showToast, setActiveRunName]);

  // Auto-refresh the History list while the History tab is open, so a run that
  // finishes elsewhere (or an import) appears without a browser reload. Polling
  // only runs while the tab is visible to avoid needless backend chatter.
  useEffect(() => {
    if (tab !== 'History') return;
    const timer = setInterval(() => void refreshBackendRuns(), 5000);
    return () => clearInterval(timer);
  }, [tab, refreshBackendRuns]);

  // ── Run queue polling ──────────────────────────────────────────────────────
  // Always poll the queue (regardless of tab) so a completion notification fires
  // wherever the user is. On each tick: refresh the visible (queued/running)
  // jobs, and for any job that newly reached a terminal state, toast once and
  // refresh History (where the finished run now lives).
  const refreshQueue = useCallback(async (): Promise<void> => {
    try {
      const resp = await fetch(`${API_BASE}/api/queue`);
      if (!resp.ok) return;
      const data = await resp.json();
      const jobs: QueueJob[] = Array.isArray(data.jobs) ? data.jobs : [];
      if (typeof data.concurrency === 'number') setQueueConcurrency(data.concurrency);
      if (typeof data.cpuCount === 'number') setQueueCpuCount(data.cpuCount);
      const previousStatuses = queueStatusRef.current;
      setQueueJobs(jobs);
      let anyFinished = false;
      for (const job of jobs) {
        const previous = previousStatuses.get(job.id);
        const becameTerminal =
          (previous === 'queued' || previous === 'running')
          && (job.status === 'done' || job.status === 'error' || job.status === 'cancelled');
        // Keyed by id AND start/finish time: a re-run reuses the job id, so an id-only
        // set swallowed every notification after the first run of that item.
        const runKey = `${job.id}|${job.startedAt ?? ''}|${job.finishedAt ?? ''}`;
        if (becameTerminal && !seenTerminalRef.current.has(runKey)) {
          seenTerminalRef.current.add(runKey);
          anyFinished = true;
          if (job.status === 'done') {
            showToast(`Run "${job.label}" finished — added to History`, 'success');
          } else if (job.status === 'error') {
            showToast(`Run "${job.label}" failed: ${job.error ?? 'unknown error'}`, 'error');
          } else {
            showToast(`Run "${job.label}" cancelled`, 'info');
          }
          window.dispatchEvent(new CustomEvent('ragnarok:log-refresh'));
        }
      }
      queueStatusRef.current = new Map(jobs.map((job) => [job.id, job.status]));
      if (anyFinished) void refreshBackendRuns();
    } catch {
      /* backend unreachable — leave the queue as-is */
    }
  }, [showToast, refreshBackendRuns]);

  // Set how many solves run at once (1 = serial queue). The backend clamps to
  // the core count and persists the choice; running jobs are never interrupted.
  /** Set the queue's concurrency; resolves to the value the SERVER applied.
   *
   *  The backend clamps to the CPU count, so the requested number and the
   *  effective one can differ — a caller reporting the mode to the user must quote
   *  what came back. Resolves to null when the update failed, so a caller can avoid
   *  claiming a mode change that never happened. */
  const handleSetQueueConcurrency = useCallback(async (value: number): Promise<number | null> => {
    try {
      const resp = await fetch(`${API_BASE}/api/queue/concurrency`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ value }),
      });
      if (!resp.ok) throw new Error((await resp.text()) || 'Failed to update concurrency.');
      const data = await resp.json();
      const applied = typeof data.concurrency === 'number' ? data.concurrency : null;
      if (applied !== null) setQueueConcurrency(applied);
      if (typeof data.cpuCount === 'number') setQueueCpuCount(data.cpuCount);
      showToast(
        applied !== null && applied > 1
          ? `Running up to ${applied} solves at once`
          : 'Queue mode — one solve at a time',
        'info',
      );
      void refreshQueue();
      return applied;
    } catch (error) {
      showToast(error instanceof Error ? error.message : 'Failed to update concurrency.', 'error');
      return null;
    }
  }, [showToast, refreshQueue]);

  // Poll fast (2.5s) while jobs are active so the Queue tab stays live and the
  // completion toast fires promptly; back off to a slow heartbeat (15s) when the
  // queue is empty (a new run is enqueued from this same client, which refreshes
  // immediately, so idle fast-polling would just be wasted chatter).
  const activeQueueJobs = queueJobs.filter((job) => job.status === 'queued' || job.status === 'running');
  const hasActiveJobs = activeQueueJobs.length > 0;
  const activePollMs = Math.max(500, settings.queuePollSeconds * 1000);
  useEffect(() => {
    void refreshQueue();
    // Active: user-configured interval (Settings → Solver). Idle: a slow
    // heartbeat (>= 15s) since a new run is enqueued from this client anyway.
    const timer = setInterval(() => void refreshQueue(), hasActiveJobs ? activePollMs : Math.max(15000, activePollMs));
    return () => clearInterval(timer);
  }, [refreshQueue, hasActiveJobs, activePollMs]);
  // A run or queue item added, renamed or removed elsewhere (an agent's submit_solve) shows at once.
  useServerChange(['queue', 'runs', 'optimise', 'solve'], () => {
    void refreshQueue();
    void refreshBackendRuns();
  });
  // A tab module installed, enabled or removed over MCP appears on the activity bar without a reload.
  useServerChange(['modules'], () => { void externalModules.refresh(); });
  // An agent changed the model of ANOTHER session (it works in its own, `bifrost`, by default): say so,
  // once per burst, and where to switch.
  useServerChange(['sessions'], (event) => {
    if (!event.sessionId || event.sessionId === DEFAULT_SESSION_ID || event.actor === 'user') return;
    const who = event.actor === 'agent' ? 'The agent' : 'An MCP client';
    showToast(`${who} changed session "${event.sessionId}" — open it in Settings → Sessions to watch it.`, 'info');
  }, { debounceMs: 1500 });

  const handleCancelQueueItem = useCallback(async (id: string) => {
    try {
      await fetch(`${API_BASE}/api/queue/${encodeURIComponent(id)}/cancel`, { method: 'POST' });
    } catch {
      /* ignore — the next poll reflects the real server state */
    }
    void refreshQueue();
  }, [refreshQueue]);

  const handleRerunQueueItem = useCallback(async (id: string) => {
    try {
      const resp = await fetch(`${API_BASE}/api/queue/${encodeURIComponent(id)}/rerun`, { method: 'POST' });
      if (!resp.ok) throw new Error(await resp.text());
      const { position } = (await resp.json()) as { position?: number };
      const posMsg = position && position > 1 ? ` — position ${position} in queue` : '';
      showToast(`Run queued${posMsg}`, 'info');
    } catch (error) {
      showToast(error instanceof Error ? error.message : 'Failed to rerun queued model.', 'error');
    }
    void refreshQueue();
  }, [refreshQueue, showToast]);

  const handleDeleteQueueItem = useCallback(async (id: string) => {
    try {
      await fetch(`${API_BASE}/api/queue/${encodeURIComponent(id)}`, { method: 'DELETE' });
    } catch {
      /* ignore — the next poll reflects the real server state */
    }
    void refreshQueue();
  }, [refreshQueue]);

  // Welcome → "Start from scratch": a fresh empty model, straight into Build.
  const handleStartFromScratch = useCallback(() => {
    resetForNewModel(createEmptyWorkbook(), 'untitled.xlsx');
    setTab('Build');
    showToast('Started a new model', 'success');
  }, [resetForNewModel, setTab, showToast]);

  // Welcome → "Start with an example": the backend copies the example's
  // project.db into the session; we rehydrate the editor from there (same path
  // as Import project) and open the guided builder.
  //
  // `stayOnTab` keeps the caller's view. Training loads a module checkpoint or
  // the prebuilt-data shortcut from inside the tutorial, and being thrown into
  // Build mid-course loses the learner's place — the whole point of the load is
  // to carry on reading the step that offered it.
  const handleLoadExample = useCallback(async (id: string, opts?: { stayOnTab?: boolean }) => {
    try {
      const { label } = await loadExample(id);
      const savedModel = await getSessionFullModel({ staticOnly: true });
      if (!savedModel) throw new Error('Example could not be read back from the session.');
      resetForNewModel(savedModel, label, { pushToSession: false });
      await refreshSeriesCounts();
      if (!opts?.stayOnTab) setTab('Build');
      showToast(`Loaded "${label}"`, 'success');
      // A bundled / older example written before the cost-basis schema is migrated on read.
      void getSessionMeta().then((meta) => presentCostBasisMigration(meta.costBasisMigration)).catch(() => undefined);
    } catch (error) {
      showToast(error instanceof Error ? error.message : 'Failed to load example.', 'error');
    }
  }, [resetForNewModel, setTab, showToast, refreshSeriesCounts, presentCostBasisMigration]);

  // Master dialog → "Derive working model": the backend has already filtered the
  // master into the session (source of truth); rehydrate the editor from there,
  // exactly like loading an example (static sheets only — series page on demand).
  const handleMasterDerived = useCallback(async (report: DeriveReport, filename?: string) => {
    const savedModel = await getSessionFullModel({ staticOnly: true });
    if (!savedModel) throw new Error('Derived model could not be read back from the session.');
    resetForNewModel(savedModel, filename, { pushToSession: false });
    await refreshSeriesCounts();
    const excluded = Object.values(report.excluded ?? {}).reduce((a, b) => a + b, 0);
    const summary = `Derived working model — ${report.snapshots} snapshots`
      + (report.years?.length ? ` (years ${report.years.join(', ')})` : '')
      + (excluded > 0 ? `, ${excluded} components set inactive` : '');
    setStatus(summary);
    showToast(summary, 'success');
    setTab('Model');
  }, [resetForNewModel, setTab, showToast, refreshSeriesCounts]);

  // Welcome → "Country starter pack" (W2): assemble a runnable workbook from a
  // recipe (importers run server-side) and merge the fragment into the editor.
  const handleLoadStarterPack = useCallback(async (iso3: string, year: string | number) => {
    try {
      const build = await buildStarterPack(iso3, year);
      handleApplyImportedFragment(build.fragment, build.label || `${iso3} starter pack`, build.countryIso || iso3);
      setTab('Model');
    } catch (error) {
      showToast(error instanceof Error ? error.message : 'Starter-pack build failed.', 'error');
    }
  }, [handleApplyImportedFragment, setTab, showToast]);

  // Import project (Queue tab): load a queued/finished item's retained model
  // snapshot into the editor as a new working project. The backend writes it to
  // the session; we then rehydrate the editor from there (static sheets only —
  // series stay server-side and page into the grid). A subsequent Run/Queue
  // makes a NEW entry, so the original queue card is left untouched.
  const handleImportQueueItem = useCallback(async (id: string) => {
    try {
      // Name the target session explicitly rather than leaning on the server's
      // default — the editor's session is the one that must receive the model.
      const resp = await fetch(
        `${API_BASE}/api/queue/${encodeURIComponent(id)}/import`
        + `?session_id=${encodeURIComponent(DEFAULT_SESSION_ID)}`,
        { method: 'POST' },
      );
      if (!resp.ok) throw new Error((await resp.text()) || 'Import failed.');
      const meta = (await resp.json()) as {
        filename?: string;
        snapshotStart?: number | null;
        snapshotEnd?: number | null;
        snapshotWeight?: number | null;
        scenario?: {
          carbonPrice?: number;
          discountRate?: number;
          constraints?: CustomConstraint[];
        };
      };
      const savedModel = await getSessionFullModel({ staticOnly: true });
      if (!savedModel) throw new Error('Imported model could not be read back from the session.');
      resetForNewModel(savedModel, meta.filename, { pushToSession: false });
      // The rehydrated model is static-only, so resetForNewModel counted zero
      // series rows — relearn them from the session meta or the Model tree lists
      // no temporal sheets at all (every sibling import path does this).
      await refreshSeriesCounts();
      // Restore the queued run's controls. The queue payload is the only place
      // they survive, and resetForNewModel has just reset the window to the
      // model's full range — so apply them after it, not before.
      if (typeof meta.snapshotStart === 'number') setSnapshotStart(meta.snapshotStart);
      if (typeof meta.snapshotEnd === 'number') setSnapshotEnd(meta.snapshotEnd);
      if (typeof meta.snapshotWeight === 'number') setSnapshotWeight(meta.snapshotWeight);
      const queuedScenario = meta.scenario ?? {};
      if (typeof queuedScenario.carbonPrice === 'number') setCarbonPrice(queuedScenario.carbonPrice);
      if (typeof queuedScenario.discountRate === 'number') {
        updateSettings({ discountRate: queuedScenario.discountRate });
      }
      if (Array.isArray(queuedScenario.constraints)) setConstraints(queuedScenario.constraints);
      setTab('Model');
      showToast('Imported queued model into the editor', 'success');
    } catch (error) {
      showToast(error instanceof Error ? error.message : 'Failed to import queued model.', 'error');
    }
  }, [resetForNewModel, setTab, showToast, updateSettings, refreshSeriesCounts]);

  const handleOpenBackendRun = async (
    name: string,
    opts?: { restoreConstraints?: boolean; asProject?: boolean },
  ) => {
    if (opts?.asProject) setRunBusy(name, 'Importing');
    try {
      if (opts?.asProject) {
        // FAST IMPORT. Promote the run into the session SERVER-SIDE (model copied
        // db→session, no full year of series through the browser), then rehydrate
        // the editor static-only and fetch the LIGHT analytics for the results.
        // The series page into the grid on demand, exactly like a fresh load.
        setStatus(`Importing ${name}…`);
        showToast(`Importing ${name} — this can take a moment for a full run.`, 'info');
        const promoteResp = await fetch(`${API_BASE}/api/runs/${encodeURIComponent(name)}/promote`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ sessionId: DEFAULT_SESSION_ID }),
        });
        if (!promoteResp.ok) {
          showToast('Stored run could not be imported.', 'error');
          return;
        }
        const promoted = (await promoteResp.json()) as {
          meta?: { costBasisMigration?: CostBasisMigration };
          scenario?: { constraints?: CustomConstraint[]; carbonPrice?: number; discountRate?: number; label?: string };
          snapshotStart?: number; snapshotEnd?: number; snapshotWeight?: number; filename?: string;
        };
        const aResp = await fetch(`${API_BASE}/api/runs/${encodeURIComponent(name)}/analytics`);
        const light = aResp.ok ? await aResp.json() : {};
        // The project's active scenario's run-mode configs (stochastic, SCLOPF, ...)
        // before the run's own recorded values, which win where they overlap.
        applyProjectConfigFromModel((light.modelStatic ?? {}) as WorkbookModel);
        handleRestoreRun(
          {
            label: light.label || promoted.filename || name,
            results: (light.result ?? {}) as RunResults,
            // Static topology only — the editor pages the series on demand; the
            // FULL model already lives in the session (promoted above).
            model: light.modelStatic ?? {},
            carbonPrice: light.scenario?.carbonPrice ?? promoted.scenario?.carbonPrice ?? 0,
            discountRate: light.scenario?.discountRate ?? promoted.scenario?.discountRate,
            carbonPriceSchedule: light.options?.carbonPriceSchedule ?? light.scenario?.carbonPriceSchedule,
            snapshotStart: promoted.snapshotStart ?? light.options?.snapshotStart ?? 0,
            snapshotEnd: promoted.snapshotEnd ?? light.options?.snapshotEnd ?? 0,
            snapshotWeight: promoted.snapshotWeight ?? light.options?.snapshotWeight ?? 1,
          },
          { loadIntoEditor: true, sessionAlreadyLoaded: true },
        );
        setActiveRunName(name);
        // handleRestoreRun swaps the MODEL but — unlike every other load path —
        // never runs resetForNewModel, so the model-derived state below would
        // keep describing the PREVIOUS project: the topbar kept the old filename
        // and the DSL box / scenario list / carrier library stayed stale. Adopt
        // them from the imported project here.
        const importedStatic = (light.modelStatic ?? {}) as WorkbookModel;
        setFilename(promoted.filename || name);
        setCustomDsl(readCustomDslFromModel(importedStatic));
        setCarbonLibrary(readCarbonLibraryFromModel(importedStatic));
        const importedCatalog = readScenarioCatalogFromModel(importedStatic);
        if (importedCatalog.scenarios.length > 0) {
          loadedScenarioLabelRef.current = importedCatalog.scenarios.find((s) => s.id === importedCatalog.activeScenarioId)?.label?.trim() ?? null;
          setScenarioCatalog(importedCatalog);
        }
        // Constraints LAST: this is the run's own record of what it solved, so it
        // wins over the catalog's copy that setScenarioCatalog may imply.
        const importedConstraints = promoted.scenario?.constraints;
        if (Array.isArray(importedConstraints)) setConstraints(importedConstraints);
        // Replace the "Importing …" notice; it used to sit there forever on
        // success, which reads as a hung import.
        setStatus(`Imported ${promoted.filename || name} — loaded into the editor.`);
        // List the session's temporal sheets in the Model tree (they're not in
        // the static model; selecting one pages its rows from the session).
        // Kept last — it awaits, and nothing above should wait on the network.
        await refreshSeriesCounts();
        // A run stored before the cost basis was stamped was migrated as it became the working model.
        await presentCostBasisMigration(promoted.meta?.costBasisMigration, { refresh: true });
        return;
      }

      // VIEW is light: the analytics endpoint omits the input model and the
      // heavy per-component output series (charts get the small carrier-level
      // series + KPIs inline).
      const resp = await fetch(`${API_BASE}/api/runs/${encodeURIComponent(name)}/analytics`);
      if (!resp.ok) {
        showToast('Stored run could not be opened.', 'error');
        return;
      }
      const bundle = await resp.json();
      const result: RunResults = bundle.result;
      handleRestoreRun({
        label: bundle.label || name,
        results: result,
        model: bundle.modelStatic,
        carbonPrice: bundle.scenario?.carbonPrice ?? 0,
        discountRate: bundle.scenario?.discountRate,
        carbonPriceSchedule: bundle.options?.carbonPriceSchedule ?? bundle.scenario?.carbonPriceSchedule,
        snapshotStart: bundle.snapshotStart ?? bundle.options?.snapshotStart ?? 0,
        snapshotEnd: bundle.snapshotEnd ?? bundle.options?.snapshotEnd ?? 0,
        snapshotWeight: bundle.snapshotWeight ?? bundle.options?.snapshotWeight ?? 1,
      }, { loadIntoEditor: false });
      // Mark this stored run as the active one so Comparison highlights it.
      setActiveRunName(name);
      if (opts?.restoreConstraints && Array.isArray(bundle.scenario?.constraints)) {
        setConstraints(bundle.scenario.constraints);
      }
      // Intentionally do NOT switch tabs here — opening a run leaves the user
      // exactly where they are.
    } catch {
      showToast('Stored run could not be opened.', 'error');
    } finally {
      if (opts?.asProject) setRunBusy(name, null);
    }
  };

  // History toolbar "View result": one selected run → its Result pane; several →
  // the Comparison pane (which reads the lightweight run metas, so it stays
  // cheap). Navigation lives here so History rows can stay action-free.
  const handleViewSelectedRuns = (names: string[]) => {
    if (names.length === 0) return;
    if (names.length === 1) {
      void handleOpenBackendRun(names[0]);
      setTab('Analytics');
      setAnalyticsSubTab('Result');
    } else {
      void handleOpenBackendRun(names[0]);
      setTab('Analytics');
      setAnalyticsSubTab('Comparison');
    }
  };

  // Run an export as a BACKGROUND JOB: POST to create it, poll until the build
  // finishes (a full-year workbook can take minutes), then stream the download
  // — the backend deletes the artefact once the bytes are sent. The browser
  // never hangs on a pending download, and progress is surfaced via toasts.
  const runExportJob = async (
    name: string,
    kind: 'xlsx' | 'package',
    parts?: string[],
  ): Promise<void> => {
    const label = kind === 'package' ? 'project (.zip)' : 'workbook (.xlsx)';
    setRunBusy(name, 'Exporting');
    try {
      const createResp = await fetch(`${API_BASE}/api/exports`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name, kind, parts }),
      });
      if (!createResp.ok) {
        throw new Error((await createResp.text()) || `Export failed (HTTP ${createResp.status}).`);
      }
      const { jobId } = (await createResp.json()) as { jobId: string };
      setStatus(`Building ${label}…`);
      showToast(`Building ${label} — this can take a moment for a full run.`, 'info');

      // Poll for completion. Generous ceiling for a full-year Result export.
      const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));
      const deadline = Date.now() + 10 * 60 * 1000;
      for (;;) {
        await sleep(800);
        const stResp = await fetch(`${API_BASE}/api/exports/${encodeURIComponent(jobId)}`);
        if (!stResp.ok) throw new Error('Export job expired before it finished.');
        const job = (await stResp.json()) as { status: string; error?: string };
        if (job.status === 'ready') break;
        if (job.status === 'error') throw new Error(job.error || 'Export build failed.');
        if (Date.now() > deadline) throw new Error('Export timed out while building.');
      }

      // Ready: trigger the download via a programmatic <a download> click. The
      // GET streams the file and the backend deletes it afterwards. (A bare
      // window.open here would be popup-blocked — it runs after the async poll,
      // outside the original click's gesture context.)
      const a = document.createElement('a');
      a.href = `${API_BASE}/api/exports/${encodeURIComponent(jobId)}/download`;
      a.rel = 'noopener';
      document.body.appendChild(a);
      a.click();
      a.remove();
      setStatus(`${label} ready — downloading.`);
      showToast(`${label} ready`, 'success');
    } catch (error) {
      const msg = error instanceof Error ? error.message : 'Export failed.';
      setStatus(msg);
      showToast(msg, 'error');
    } finally {
      setRunBusy(name, null);
    }
  };

  // Explicit Excel export — the ONLY path that creates a workbook (the backend
  // never auto-writes xlsx). `parts` mirrors the Export dialog's checkboxes.
  // Export one or more stored runs as Excel workbooks. Runs are built and
  // downloaded sequentially so a multi-select doesn't fire N concurrent export
  // jobs at the backend (or N simultaneous browser downloads).
  const handleDownloadBackendXlsx = (names: string[], parts?: string[]) => {
    void (async () => {
      for (const name of names) await runExportJob(name, 'xlsx', parts);
    })();
  };

  // Export one or more stored runs as full Ragnarok Project packages (.zip of
  // all three files: bundle JSON + meta JSON + readable xlsx). Sequential, same
  // rationale as the xlsx path above.
  const handleExportBackendProject = (names: string[]) => {
    void (async () => {
      for (const name of names) await runExportJob(name, 'package');
    })();
  };

  const handleDeleteBackendRuns = async (names: string[]) => {
    // Delete all selected, then refresh once.
    names.forEach((name) => setRunBusy(name, 'Deleting'));
    await Promise.all(
      names.map((name) =>
        fetch(`${API_BASE}/api/runs/${encodeURIComponent(name)}`, { method: 'DELETE' }).catch(() => undefined),
      ),
    );
    names.forEach((name) => setRunBusy(name, null));
    setActiveRunName((current) => (current && names.includes(current) ? null : current));
    void refreshBackendRuns();
  };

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

  const handleImportTsSheet = (sheet: TsSheetName, rows: GridRow[]) => {
    // Canonicalise to ISO-`T` snapshots + `snapshot`-first column order at the
    // CSV/manual import boundary so the in-memory model stays PyPSA-canonical.
    const canonical = canonicalizeTemporalRows(rows, settings.dateFormat);
    setModel((current) => ({ ...current, [sheet]: canonical }));
    // Keep the tree's series-count map in step (imported sheet now has rows;
    // an empty import clears it).
    setSessionSeriesCounts((c) => {
      const next = { ...c };
      if (canonical.length > 0) next[String(sheet)] = canonical.length;
      else delete next[String(sheet)];
      return next;
    });
    // Time-series live in the backend session (static merges skip them) —
    // replace the sheet there too, like the Model tab's CSV import does. The
    // current row count comes from the BACKEND (the mirror strips series).
    // A sheet the session has never held is CREATED by this patch (the store
    // creates a series sheet on first write), which is how an empty profile gets
    // its first rows. The write must not be silent either way: the session is
    // what a run and every export read, so an unpersisted profile would simply
    // not be in the solve — the exact kind of quiet loss this app has been bitten
    // by. Report the failure and reconcile the tree's counts with the server.
    void (async () => {
      try {
        const previous = await getSheetPage(String(sheet), { offset: 0, limit: 0 })
          .then((page) => page.total)
          .catch(() => 0);
        await patchSheet(String(sheet), [
          ...(previous ? [{ op: 'deleteRows' as const, rows: Array.from({ length: previous }, (_, i) => i) }] : []),
          ...canonical.map((r) => ({ op: 'addRow' as const, values: r as Record<string, unknown> })),
        ]);
        await refreshSeriesCounts();
      } catch (error) {
        const msg = error instanceof Error ? error.message : 'unknown error';
        setStatus(`${sheet} was NOT saved to the session: ${msg}`);
        showToast(
          `${sheet} could not be saved to the backend session (${msg}) — a run or export will not see it. `
          + 'Load or create a model first, then re-import.',
          'error',
        );
      }
    })();
    if (canonical.length > 0) {
      showToast(`Imported ${canonical.length} rows into ${sheet}`, 'success');
      setStatus(`Imported ${canonical.length} rows into ${sheet}.`);
    } else {
      showToast(`Cleared ${sheet}`, 'success');
      setStatus(`Cleared ${sheet}.`);
    }
  };

  /**
   * The input workbook's bytes, built by the BACKEND from the session.
   *
   * Save used to serialise the React model with SheetJS, but the browser holds
   * no time-series (they live in the session db and page into the grid), so
   * every saved file came out with `loads-p_set`, `generators-p_max_pu`, … and
   * the rest of the temporal input missing. The server has the whole model, so
   * it writes the workbook (and a full-year build never touches the tab's heap).
   * Static edits still win: they travel in the posted `model`.
   */
  const inputWorkbookBytes = useCallback(async (): Promise<ArrayBuffer> => {
    const resp = await fetch(`${API_BASE}/api/export/workbook`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        sessionId: DEFAULT_SESSION_ID,
        model: prepareModelForBackend(model),
        result: {},
        ...buildExportBody(),
      }),
    });
    if (!resp.ok) {
      throw new Error((await resp.text()) || `Save failed (HTTP ${resp.status})`);
    }
    return await resp.arrayBuffer();
  }, [buildExportBody, model, prepareModelForBackend]);

  const saveAsWorkbook = async () => {
    const saver = (window as any).showSaveFilePicker;
    const suggestedName = filename || 'ragnarok_case.xlsx';
    if (!saver) {
      const requestedRaw = await promptDialog('Save workbook as', { title: 'Save workbook', defaultValue: suggestedName, confirmText: 'Save' });
      // Cancel (null) must abort: it used to fall back to the suggested name and
      // save anyway.
      if (requestedRaw === null || requestedRaw === undefined) return;
      const requested = requestedRaw.trim() || suggestedName;
      try {
        const bytes = await inputWorkbookBytes();
        downloadBytes(bytes, requested, XLSX_MEDIA_TYPE);
      } catch (error) {
        const msg = error instanceof Error ? error.message : 'Save failed.';
        setStatus(msg);
        showToast(msg, 'error');
        return;
      }
      setFilename(requested);
      setStatus(`Saved workbook as ${requested}.`);
      showToast(`Saved as ${requested}`, 'success');
      return;
    }
    try {
      // Pick FIRST, build after: showSaveFilePicker needs the click's transient
      // user activation, which awaiting the build would spend.
      const handle = await saver({
        suggestedName,
        types: [{ description: 'Excel Workbook', accept: { 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet': ['.xlsx'] } }],
      });
      const bytes = await inputWorkbookBytes();
      const writable = await handle.createWritable();
      await writable.write(bytes);
      await writable.close();
      setFileHandle(handle);
      setFilename(handle.name || suggestedName);
      setStatus(`Saved workbook as ${handle.name || suggestedName}.`);
      showToast(`Saved as ${handle.name || suggestedName}`, 'success');
    } catch (error) {
      if ((error as Error)?.name !== 'AbortError') {
        // Surface the server's reason — the workbook is built there now, so
        // "Save failed." on its own leaves the user nothing to act on.
        const msg = error instanceof Error && error.message ? error.message : 'Save failed.';
        setStatus(`Save As failed: ${msg}`);
        showToast(msg, 'error');
      }
    }
  };

  const saveWorkbook = async () => {
    if (!fileHandle) {
      await saveAsWorkbook();
      return;
    }
    let bytes: ArrayBuffer;
    try {
      bytes = await inputWorkbookBytes();
    } catch (error) {
      // The workbook is built server-side (it's the only place the full model
      // lives) — a build failure must surface, never fall through to Save As
      // with a half-written file.
      const msg = error instanceof Error ? error.message : 'Save failed.';
      setStatus(msg);
      showToast(msg, 'error');
      return;
    }
    try {
      const writable = await fileHandle.createWritable();
      await writable.write(bytes);
      await writable.close();
      setStatus(`Saved workbook ${filename}.`);
    } catch {
      await saveAsWorkbook();
    }
  };

  // Add the current run configuration as a named scenario, from the Run console.
  const handleAddScenarioFromConsole = useCallback(async () => {
    const nextIndex = scenarioCatalog.scenarios.length + 1;
    const label = (await promptDialog('Name this scenario', {
      title: 'Add as scenario', defaultValue: `Scenario ${nextIndex}`, confirmText: 'Add',
    }))?.trim();
    if (!label) return;
    const scenario = captureCurrentScenario({ label, notes: '' });
    setScenarioCatalog((current) => ({ activeScenarioId: scenario.id, scenarios: [...current.scenarios, scenario] }));
    setStatus(`Added scenario: ${scenario.label}`);
    showToast(`Scenario added: ${scenario.label}`, 'success');
  }, [scenarioCatalog.scenarios.length, promptDialog, captureCurrentScenario, showToast]);

  // Run a batch of scenarios: set the queue concurrency (1 = in order, N =
  // parallel), sync the model once, then enqueue one run per scenario — each
  // with its own settings + model overrides baked into the payload. The queue
  // does the ordering/parallelism; results land in History → Analytics.
  const [batchBusy, setBatchBusy] = useState(false);
  const handleRunBatch = useCallback(async (ids: string[], mode: 'sequential' | 'parallel', concurrency: number) => {
    const presets = ids
      .map((id) => scenarioCatalog.scenarios.find((s) => s.id === id))
      .filter((s): s is ScenarioPreset => !!s);
    if (presets.length === 0) return;
    // A scenario run takes its constraints from each SAVED preset, never from
    // the live table — so edits made in Market & Policy that were not saved back
    // into the active scenario would be dropped without a trace (the run's
    // narrative would simply not mention them). Refuse rather than solve a
    // scenario the user did not configure. The DSL box IS read live below, which
    // makes the silent half of this even easier to miss.
    // Scoped to a batch that actually CONTAINS the active scenario. The run bar
    // runs the selected rows (or all of them when nothing is selected), so
    // guarding on the active scenario unconditionally blocked the whole batch over
    // unsaved edits belonging to a scenario that was not even being run — and
    // nothing queued.
    const activeInBatch = !!activeScenario && presets.some((p) => p.id === activeScenario.id);
    if (activeInBatch && !sameConstraintSet(constraints, activeScenario!.constraints)) {
      showToast(
        `Run blocked — the constraints table has edits that are not saved into scenario “${activeScenario!.label}”, `
        + 'and a scenario run uses each scenario\'s SAVED constraints. Click “Update scenario from current” in '
        + 'Settings → Scenarios to save them, or use the top-bar Run button to run the live settings.',
        'error',
      );
      return;
    }
    setBatchBusy(true);
    try {
      // Custom-DSL constraints are shared across all scenarios (per-model).
      const constraintSpecs = parseConstraintDsl(customDsl)
        .map((line) => line.spec).filter((s): s is ConstraintSpec => !!s);
      const modelForRun = prepareModelForBackend(model);
      setModel(modelForRun);
      await putStaticModel(modelForRun);
      const requestedConcurrency = mode === 'sequential' ? 1 : Math.max(2, concurrency);
      // The server clamps to the CPU count — report what it APPLIED, not what we
      // asked for, so the status line cannot promise a parallelism that is not
      // running.
      const appliedConcurrency = await handleSetQueueConcurrency(requestedConcurrency);
      const slots = appliedConcurrency ?? requestedConcurrency;
      // An EXPLICIT solver-thread count is handed to every solve verbatim
      // (`_resolve_cores` only splits the machine when threads are Auto/0). Run N
      // of those at once and the batch oversubscribes the CPU and thrashes — often
      // slower than running in order. Warn; do not silently override the setting.
      if (slots > 1 && settings.solverThreads > 0 && slots * settings.solverThreads > queueCpuCount) {
        showToast(
          `${slots} parallel solves × ${settings.solverThreads} solver threads = `
          + `${slots * settings.solverThreads} threads on ${queueCpuCount} cores. `
          + 'Set solver threads to Auto in Settings so each solve gets an equal share, '
          + 'or lower the parallelism.',
          'error',
        );
      }
      const uiBase = {
        filename, dateFormat: settings.dateFormat,
        solverThreads: settings.solverThreads, solverType: settings.solverType,
        solveAcceptance: settings.solveAcceptance, objectiveAutoScale: settings.objectiveAutoScale,
        advancedSolve: settings.advancedSolve,
        backend: settings.backend,
        currencySymbol: settings.currencySymbol,
      };
      // Ensure every run in the batch gets a DISTINCT run name. The run name is
      // derived from runLabel + a 1-second timestamp, so two scenarios that share
      // a label (nothing enforces uniqueness) would derive the same name and, run
      // in parallel, could clobber each other's History entry. Disambiguate any
      // duplicate labels here (the backend also atomically reserves the name).
      const seenLabels = new Map<string, number>();
      const runLabelFor = (label: string): string => {
        const n = (seenLabels.get(label) ?? 0) + 1;
        seenLabels.set(label, n);
        return n === 1 ? label : `${label} #${n}`;
      };
      let queued = 0;
      for (const preset of presets) {
        const { scenario, options } = buildRunPayload(preset, { ...uiBase, scenarioLabel: preset.label }, constraintSpecs);
        // runLabel leads the run-name derivation, so a distinct runLabel per run
        // gives distinct History entries.
        options.runLabel = runLabelFor(preset.label);
        options.dryRun = false; // the Run dialog's switch, which the project keeps, is not for this button
        const resp = await fetch(`${API_BASE}/api/queue`, {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ sessionId: DEFAULT_SESSION_ID, scenario, options }),
        });
        if (resp.ok) queued += 1;
      }
      void refreshQueue();
      // The queue concurrency is a GLOBAL setting; make its new value explicit so
      // a later single Run isn't surprised to inherit parallel execution.
      setStatus(`Queued ${queued}/${presets.length} scenarios. Queue now runs ${mode === 'sequential' ? 'one at a time (in order)' : `up to ${concurrency} at once`} — change it any time in the Queue tab. Results land in History → Analytics → Comparison.`);
      showToast(`Queued ${queued} scenario${queued === 1 ? '' : 's'}`, queued === presets.length ? 'success' : 'error');
    } catch (e) {
      showToast(e instanceof Error ? e.message : 'Batch run failed.', 'error');
    } finally {
      setBatchBusy(false);
    }
  }, [scenarioCatalog.scenarios, activeScenario, constraints, customDsl, model, prepareModelForBackend, handleSetQueueConcurrency, queueCpuCount, filename, settings.dateFormat, settings.solverThreads, settings.solverType, settings.solveAcceptance, settings.objectiveAutoScale, settings.advancedSolve, settings.currencySymbol, settings.backend, refreshQueue, showToast]);

  const handleRunModel = async (staged = false) => {
    const snapshotCount = snapshotEnd - snapshotStart;
    // An empty / inverted window would solve nothing (or, server-side, fall back to
    // a single snapshot) and still look like a run: refuse it up front.
    if (!Number.isFinite(snapshotCount) || snapshotCount <= 0) {
      const msg = `Run blocked - the snapshot window ${snapshotStart} to ${snapshotEnd} is empty. `
        + 'Set the end after the start in the Run dialog.';
      setStatus(msg);
      showToast(msg, 'error');
      return;
    }
    // A load's full-model push may still be in flight (or may have failed): a run
    // submits by session id, so it must wait for - and check - the latest upload.
    if (!(await modelPushRef.current)) {
      const msg = 'Run blocked - the model has not reached the backend session. Reload the model and retry.';
      setStatus(msg);
      showToast(msg, 'error');
      return;
    }
    // Parse the constraint DSL with per-line errors: invalid lines are NOT
    // applied, and that must never be silent — warn loudly before the run so
    // "constraint I typed had a typo" can't masquerade as a clean result.
    const dslLines = parseConstraintDsl(customDsl);
    const dslErrors = dslLines.filter((line) => line.error);
    if (dslErrors.length > 0) {
      const first = dslErrors[0];
      showToast(
        `${dslErrors.length} custom-constraint line(s) have syntax errors and are NOT applied `
        + `(line ${first.lineNo}: ${first.error}). Fix them in Market & Policy → Advanced Constraints.`,
        'error',
      );
    }
    // A carrier constraint only binds when its carrier matches a GENERATOR's
    // carrier — the solver resolves `generators.carrier` and silently skips the
    // rest with a note nobody reads. Block the run instead: an ignored cap that
    // returns a clean-looking result is worse than no result (same reasoning as
    // the DSL syntax guard above).
    const unresolved = unresolvedCarrierConstraints(constraints, generatorCarriers(model));
    if (unresolved.length > 0) {
      const names = unresolved.map((c) => `“${c.label || c.metric}”`).join(', ');
      const known = generatorCarriers(model);
      showToast(
        `Run blocked — ${unresolved.length} enabled constraint(s) reference a carrier no generator uses: ${names}. `
        + (known.length > 0
          ? `This model's generator carriers are: ${known.join(', ')}. `
          : 'This model has no generator carriers. ')
        + 'Fix or disable them in Market & Policy → Standard Constraints.',
        'error',
      );
      return;
    }
    // Build the run body from a preset snapshot of the LIVE controls, via the
    // same pure builder the batch runner uses (so single + batch runs are
    // identical). captureCurrentScenario() is the inverse of applyScenarioPreset.
    const constraintSpecs = dslLines.map((line) => line.spec).filter((s): s is ConstraintSpec => !!s);
    const { scenario, options } = buildRunPayload(
      captureCurrentScenario(),
      {
        scenarioLabel: activeScenario?.label ?? null,
        filename,
        dateFormat: settings.dateFormat,
        solverThreads: settings.solverThreads,
        solverType: settings.solverType,
        solveAcceptance: settings.solveAcceptance,
        objectiveAutoScale: settings.objectiveAutoScale,
        advancedSolve: settings.advancedSolve,
        backend: settings.backend,
        currencySymbol: settings.currencySymbol,
      },
      constraintSpecs,
    );

    setRunDialogOpen(false);

    // Same ISO normalization as import/open so the backend always receives
    // canonical snapshot timestamps (and the grid stays in sync).
    const modelForRun = prepareModelForBackend(model);
    setModel(modelForRun);

    // Sync static edits to the session (MERGE — the browser only holds static
    // sheets; the backend keeps the heavy series it already has), then submit by
    // sessionId only. The backend snapshots the session model into the queue
    // item, so later edits can't change an already-queued run.
    try {
      await putStaticModel(modelForRun);
    } catch {
      setStatus('Could not sync the model to the backend session.');
      showToast('Could not reach the backend to start the run.', 'error');
      return;
    }

    if (dryRun) {
      setStatus('Validating model structure...');
      try {
        const response = await fetch(`${API_BASE}/api/validate`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ sessionId: DEFAULT_SESSION_ID, scenario, options }),
        });
        if (!response.ok) {
          const detail = await response.text().catch(() => '');
          throw new Error(detail || `Validation failed (HTTP ${response.status})`);
        }
        const result = await response.json();
        setValidateResult(result);
        // Don't auto-switch tabs — the pass/fail is reported via the toast/status
        // below; the user opens Analytics → Validation themselves for detail.
        const vMsg = result.valid ? 'Validation passed.' : `Validation failed: ${result.errors.length} error(s).`;
        setStatus(vMsg);
        showToast(vMsg, result.valid ? 'success' : 'error');
      } catch (error) {
        const msg = error instanceof Error ? error.message : 'Validation request failed.';
        setStatus(msg);
        showToast(msg, 'error');
      }
      return;
    }

    // Enqueue the run on the backend's serial queue and return immediately. The
    // queue poller notifies on completion and the finished run appears in
    // History — the UI never blocks on a live solve here. ``staged`` parks the
    // job ("Queue next Run") so it won't auto-run until the user activates it
    // from the Queue tab; the default ("Run") runs now if idle, else next.
    setStatus(staged ? `Staging run — ${snapshotCount} snapshots…` : `Queuing run — ${snapshotCount} snapshots…`);
    try {
      const resp = await fetch(`${API_BASE}/api/queue${staged ? '?staged=true' : ''}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        // Stated, because the project may still hold the switch as it was a moment ago.
        body: JSON.stringify({ sessionId: DEFAULT_SESSION_ID, scenario, options: { ...options, dryRun: false } }),
      });
      if (!resp.ok) {
        throw new Error((await resp.text()) || `Failed to queue run (status ${resp.status}).`);
      }
      const { position } = (await resp.json()) as { id: string; position: number };
      if (staged) {
        setStatus('Run staged. Activate it from the Queue tab when you want it to run.');
        showToast('Run staged for later', 'info');
      } else {
        const posMsg = position > 1 ? ` — position ${position} in queue` : '';
        setStatus(`Run queued${posMsg}. You'll be notified when it finishes; it then appears in History.`);
        showToast(`Run queued${posMsg}`, 'info');
      }
      void refreshQueue();
    } catch (error) {
      const msg = error instanceof Error ? error.message : 'Failed to queue run.';
      setStatus(msg);
      showToast(msg, 'error');
    }
  };

  // "Export LP" in the Run dialog: the same run body as a run, written to an LP file on the server and downloaded; nothing is solved.
  const [exportLpBusy, setExportLpBusy] = useState(false);
  const handleExportLp = async () => {
    setExportLpBusy(true);
    try {
      if (!(await modelPushRef.current)) throw new Error('The model has not reached the backend session. Reload the model and retry.');
      const constraintSpecs = parseConstraintDsl(customDsl).map((line) => line.spec).filter((s): s is ConstraintSpec => !!s);
      const { scenario, options } = buildRunPayload(
        captureCurrentScenario(),
        {
          scenarioLabel: activeScenario?.label ?? null, filename, dateFormat: settings.dateFormat,
          solverThreads: settings.solverThreads, solverType: settings.solverType, solveAcceptance: settings.solveAcceptance,
          objectiveAutoScale: settings.objectiveAutoScale, advancedSolve: settings.advancedSolve, currencySymbol: settings.currencySymbol, backend: settings.backend,
        },
        constraintSpecs,
      );
      await putStaticModel(prepareModelForBackend(model));
      const info = await exportAndDownloadLp({ scenario, options }, `${(activeScenario?.label ?? 'model').replace(/[^A-Za-z0-9_.-]+/g, '_')}.lp`);
      showToast(`LP exported: ${info.variables} variables, ${info.constraints} constraints, ${Math.round(info.bytes / 1024)} KB`, 'success');
    } catch (e) {
      showToast(e instanceof Error ? e.message : 'LP export failed', 'error');
    } finally {
      setExportLpBusy(false);
    }
  };

  // ── Metric series derived data ────────────────────────────────────────────

  const rawSystemDispatchRows: TimeSeriesRow[] = (displayResults?.dispatchSeries || []).map(normalizeSeriesPoint);
  const systemDispatchRows: TimeSeriesRow[] = rawSystemDispatchRows;
  const inferredDispatchKeys = Array.from(
    new Set(systemDispatchRows.flatMap((row) => Object.keys(row).filter((key) => !['label', 'timestamp', 'total', 'period'].includes(key)))),
  );
  const dispatchKeys =
    inferredDispatchKeys.length > 0
      ? orderByCarrierRows(model.carriers, inferredDispatchKeys)
      : (displayResults?.carrierMix || []).map((item) => item.label).filter(Boolean);
  const systemDispatchSeries: TimeSeriesSeries[] = dispatchKeys.map((key) => ({ key, label: key, color: carrierColor(key) }));

  const storageRows: TimeSeriesRow[] = (displayResults?.storageSeries || []).map((point) => ({ label: point.label, timestamp: point.timestamp, charge: point.charge, discharge: point.discharge, state: point.state }));

  // Seed a default chart card when results first arrive; don't reset on map-focus changes.
  useEffect(() => {
    if (!displayResults) {
      setChartSections([]);
      return;
    }
    setChartSections([
      {
        id: 1,
        focusType: 'system',
        focusKeys: [],
        groupBy: 'carrier',
        busFilter: [],
        carrierFilter: [],
        metricKey: 'dispatch',
        chartType: 'area',
        timeframe: 'hourly',
        startIndex: 0,
        endIndex: Math.max((displayResults.dispatchSeries.length || 1) - 1, 0),
        stacked: true,
      },
    ]);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [displayResults]);

  return (
    <div className="studio-shell">
      {!settingsPendingReload && tab !== 'Settings' && tab !== 'Market' && tab !== 'PostAnalysis' && (
        <SettingProblemsBanner onOpen={handleSettingsNavigate} />
      )}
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
        Layout: [Brand] [Run] [Clear]   …spacer…   <filename> <status>
        View switching lives in the far-left activity bar (see below).
        File ops other than Clear live in Model view's toolbar only. */}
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
            Ragnarok
          </button>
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
          <button
            className="tb-btn tb-btn--muted"
            onClick={async () => {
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
            }}
            title="Remove the loaded model (frontend + backend), keep settings"
          >
            Clear
          </button>
          <button
            className="tb-btn tb-btn--muted"
            onClick={async () => {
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
            }}
            title="Remove the loaded model AND wipe every persisted UI preference"
          >
            Clear cache
          </button>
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
        </div>
        <div className="topbar-right">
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
          <span className="topbar-file" title={filename}>{filename}</span>
          {/* runMeta is absent on reconstructed bundles (imported projects /
              light restored runs) — an unguarded read here crashed the whole
              app at boot when such a run was the restored one. */}
          {displayResults?.runMeta && (
            <span className="topbar-run-meta">{displayResults.runMeta.snapshotCount} snaps · {Number((displayResults.runMeta.snapshotWeight ?? 1).toFixed(2))}h</span>
          )}
          <span className="topbar-status" title={status}>{status}</span>
        </div>
      </header>

      <div className="workspace-body">
        <ActivityBar
          tab={tab}
          onTabChange={setTab}
          validateResult={validateResult}
          pluginCount={frontendPlugins.installed.length}
          enabledModules={enabledModules}
          externalEntries={externalModules.installed
            .filter((m) => m.enabled)
            .map((m) => ({
              id: m.manifest.id,
              label: m.manifest.label,
              hint: m.manifest.hint ?? m.manifest.label,
              order: m.manifest.order ?? 200,
            }))}
        />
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
                // Same effect as the top-bar Clear: drop the model on both sides,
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

      {/* Guided tour: offers itself on first run, driven by features/core/training/tour/steps.ts. */}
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
