import { PLACE_SESSION } from 'app/place/session';
import { ChangeEvent, useCallback, useRef } from 'react';
import { getSessionFullModel, getSessionMeta, putStaticModel } from 'app/session/api/session';
import { flushAppState } from 'app/project_settings/logic/appState';
import type { ModelLoad } from 'app/session/useModelLoad';
import type { WorkingModel } from 'app/session/useWorkingModel';
import type { AppSettings } from 'app/project_settings/logic/types';
import type { Offered } from 'app/register/register';
import type { ShownRun } from 'app/runs/useShownRun';
import type { RunControls } from 'app/run_settings/useRunControls';
import type { Scenarios } from 'app/run_settings/useScenarios';
import type { OpenRun, RunSubmit } from 'app/register/taken';
import type { StoredRuns } from 'app/runs/useStoredRuns';
import { API_BASE } from 'app/constants';
import { ProjectLoadResponse, RunResults, WorkspaceTab } from 'app/types';
import { snapshotMaxFromWorkbook } from 'app/utils/helpers';
import { createEmptyWorkbook, normalizeInputDatesToIso } from 'app/workbook/workbook';
import { useToast } from 'app/components/Toast';
import { loadExample } from './api';
import { projectBaseName } from './files';

type DeriveReport = Parameters<React.ComponentProps<Offered<'master.MasterModelDialog'>>['onDerived']>[0];

/** Whole projects: import, export, the bundled examples, an empty start, and a model derived from the master. */
export function useProjectFiles({
  workingModel, runControls, scenarios, shownRun, modelLoad, storedRuns, openRun, runSubmit, settings, setStatus, setTab,
}: {
  workingModel: WorkingModel;
  runControls: RunControls;
  scenarios: Scenarios;
  shownRun: ShownRun;
  modelLoad: ModelLoad;
  storedRuns: StoredRuns;
  openRun: OpenRun;
  runSubmit: RunSubmit;
  settings: AppSettings;
  setStatus: (status: string) => void;
  setTab: (tab: WorkspaceTab) => void;
}) {
  const { showToast } = useToast();
  const { model, prepareModelForBackend, refreshSeriesCounts } = workingModel;
  const { setConstraints } = runControls;
  const { filename, applyProjectConfigFromModel } = scenarios;
  const { activeRunName, setActiveRunName, analyticsModel, displayResults } = shownRun;
  const { resetForNewModel, presentCostBasisMigration } = modelLoad;
  const { refreshBackendRuns } = storedRuns;
  const { handleRestoreRun, handleOpenBackendRun } = openRun;
  const { buildExportBody } = runSubmit;

  const projectImportInputRef = useRef<HTMLInputElement | null>(null);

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
        const resp = await fetch(`${API_BASE}/api/project-file?session_id=${encodeURIComponent(PLACE_SESSION)}`, { method: 'POST', body: form });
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
      const unread = bundle.notes ?? [];
      // A file that carries solved results is stored as a run by the server (`runName`):
      // open it exactly like History's "Import project" (model into the editor, results
      // read from the run routes), so the browser never derives a metric from the upload.
      if (bundle.runName) {
        await refreshBackendRuns();
        await handleOpenBackendRun(bundle.runName, { asProject: true, restoreConstraints: true });
        setStatus([`Imported project: ${file.name} — model loaded into the editor, results stored in History.`, ...unread].join(' '));
        showToast([`Project loaded (${file.name})`, ...unread].join('. '), unread.length ? 'info' : 'success');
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
      setStatus([`Imported project: ${file.name} — loaded into the editor.`, ...unread].join(' '));
      showToast([`Project loaded (${file.name})`, ...unread].join('. '), unread.length ? 'info' : 'success');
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

  // Save Project File: the session's project.db — model plus every app setting — as one file.
  const handleExportProjectFile = async () => {
    try {
      // The editor's unsynced static edits go in first, so the file is what the screen shows.
      await putStaticModel(prepareModelForBackend(model));
      await flushAppState();
      const resp = await fetch(`${API_BASE}/api/project-file?session_id=${encodeURIComponent(PLACE_SESSION)}`);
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
      showToast('Project exported as it was solved (.zip of the run shown). Edits since that run are not in it: Save Project File has them.', 'success');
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
          sessionId: PLACE_SESSION,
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
    const undated = Object.values(report.noBuildYear ?? {}).flat();
    const unread = Object.values(report.unreadActive ?? {}).flat();
    const excluded = Object.values(report.excluded ?? {}).reduce((a, b) => a + b, 0);
    const summary = `Derived working model — ${report.snapshots} snapshots`
      + (report.years?.length ? ` (years ${report.years.join(', ')})` : '')
      + (excluded > 0 ? `, ${excluded} components set inactive` : '')
      + (undated.length ? ` (${undated.length} of them have a lifetime but no build_year: ${undated.slice(0, 4).join(', ')}${undated.length > 4 ? ', ...' : ''})` : '')
      + (unread.length ? ` (the active cell of ${unread.join(', ')} says neither yes nor no: they count as active)` : '');
    setStatus(summary);
    showToast(summary, 'success');
    setTab('Model');
  }, [resetForNewModel, refreshSeriesCounts, setStatus, showToast, setTab]);

  return {
    projectImportInputRef, handleImportProject, handleExportProjectFile, handleExportProject, handleStartFromScratch, handleLoadExample,
    handleMasterDerived,
  };
}
