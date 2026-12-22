import { ChangeEvent, useRef } from 'react';
import { DEFAULT_SESSION_ID, getSessionMeta, isSeriesSheet, putSessionModel, seriesSheetCounts } from 'features/core/session/api/session';
import type { CostBasisMigration } from 'features/core/session/api/session';
import type { ModelLoad } from 'features/core/session/useModelLoad';
import type { WorkingModel } from 'features/core/session/useWorkingModel';
import { adoptProjectAppState, disarmAppStateCapture, withoutAppStateSheet } from 'features/core/settings/logic/appState';
import type { AppSettings } from 'features/core/settings/logic/types';
import { readCustomDslFromModel } from 'features/modules/constraints/logic/custom';
import type { ShownRun } from 'features/results/useShownRun';
import { normalizeRollingConfig } from 'features/run/options/logic/rolling';
import { readCarbonLibraryFromModel } from 'features/run/scenarios/logic/carbonLibrary';
import { readScenarioCatalogFromModel } from 'features/run/scenarios/logic/scenarios';
import type { RunControls } from 'features/run/scenarios/useRunControls';
import type { Scenarios } from 'features/run/scenarios/useScenarios';
import { API_BASE } from 'lib/constants';
import { CarbonPriceScheduleEntry, CustomConstraint, RunResults, WorkbookModel, WorkspaceTab } from 'lib/types';
import { snapshotMaxFromWorkbook } from 'lib/utils/helpers';
import { canonicalizeOutputSeries } from 'lib/workbook/workbook';
import { useToast } from 'shared/components/Toast';
import type { StoredRuns } from './useStoredRuns';

/** Opens a stored run, to look at its results or as the working project, and imports result files as runs. */
export function useOpenRun({
  workingModel, runControls, scenarios, shownRun, modelLoad, storedRuns, settings, updateSettings, setStatus, setTab,
}: {
  workingModel: WorkingModel;
  runControls: RunControls;
  scenarios: Scenarios;
  shownRun: ShownRun;
  modelLoad: ModelLoad;
  storedRuns: StoredRuns;
  settings: AppSettings;
  updateSettings: (patch: Partial<AppSettings>) => void;
  setStatus: (status: string) => void;
  setTab: (tab: WorkspaceTab) => void;
}) {
  const { showToast } = useToast();
  const { setModel, clearHistory, trackModelPush, userLoadedRef, setSessionSeriesCounts, refreshSeriesCounts } = workingModel;
  const {
    setMaxSnapshots, setSnapshotStart, setSnapshotEnd, setSnapshotWeight, setConstraints, setCarbonPrice, setPathwayConfig, setRollingConfig,
    setCustomDsl, setCarbonPriceSchedule, setCarbonLibrary,
  } = runControls;
  const { setScenarioCatalog, loadedScenarioLabelRef, setFilename, projectNameRef, applyProjectConfigFromModel } = scenarios;
  const { setAnalyticsSubTab, setResults, setResultsModel, setActiveRunName } = shownRun;
  const { presentCostBasisMigration } = modelLoad;
  const { refreshBackendRuns, setConvertingImports, setRunBusy } = storedRuns;

  const resultImportInputRef = useRef<HTMLInputElement | null>(null);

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
        projectNameRef.current = promoted.filename || name;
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

  return {
    resultImportInputRef, handleRestoreRun, handleOpenBackendRun, handleViewSelectedRuns, handleImportResultXlsx,
  };
}

export type OpenRun = ReturnType<typeof useOpenRun>;
