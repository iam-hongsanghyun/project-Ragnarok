import { PLACE_SESSION } from 'app/place/session';
import { ChangeEvent, useRef, useState } from 'react';
import { getSessionFullModel } from 'app/session/api/session';
import type { ModelLoad } from 'app/session/useModelLoad';
import type { WorkingModel } from 'app/session/useWorkingModel';
import type { AppSettings } from 'app/project_settings/logic/types';
import { projectBaseName } from 'file/files/project_file/files';
import { countComponentRows, withSessionSeries } from 'app/workbook/modelRows';
import { dslToSpecs } from 'app/run_settings/logic/modelSettings';
import type { ShownRun } from 'app/runs/useShownRun';
import type { RunControls } from 'app/run_settings/useRunControls';
import type { Scenarios } from 'app/run_settings/useScenarios';
import { use } from 'app/register/register';
import type { OpenRun } from 'app/register/taken';
import type { StoredRuns } from 'app/runs/useStoredRuns';
import { API_BASE } from 'app/constants';
import { WorkbookModel, WorkspaceTab } from 'app/types';
import { normalizeInputDatesToIso } from 'app/workbook/workbook';
import { useToast } from 'app/components/Toast';
import { EXPORT_ENDPOINT, PypsaExportKind } from './api';

/** PyPSA's own file formats: netCDF, HDF5, the CSV folder and the PyPSA workbook. */
export function usePypsaFiles({
  workingModel, runControls, scenarios, shownRun, modelLoad, storedRuns, openRun, settings, setStatus, setTab,
}: {
  workingModel: WorkingModel;
  runControls: RunControls;
  scenarios: Scenarios;
  shownRun: ShownRun;
  modelLoad: ModelLoad;
  storedRuns: StoredRuns;
  openRun: OpenRun;
  settings: AppSettings;
  setStatus: (status: string) => void;
  setTab: (tab: WorkspaceTab) => void;
}) {
  const { showToast } = useToast();
  const { model, prepareModelForBackend } = workingModel;
  const { constraints, carbonPrice, customDsl } = runControls;
  const { filename } = scenarios;
  const { setAnalyticsSubTab, setActiveRunName } = shownRun;
  const { resetForNewModel } = modelLoad;
  const { refreshBackendRuns } = storedRuns;
  const { handleOpenBackendRun } = openRun;

  const [pypsaIoOpen, setPypsaIoOpen] = useState(false);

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
          sessionId: PLACE_SESSION,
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
      // A PyPSA file cannot hold everything of a project: the server says what is not in it.
      const leftOut = decodeURIComponent(resp.headers.get('X-Ragnarok-Left-Out') ?? '');
      const said = leftOut ? `Exported ${filenameOut}. Not in this file: ${leftOut}. Save Project File keeps everything.` : `Exported ${filenameOut}`;
      setStatus(said);
      showToast(said, leftOut ? 'info' : 'success');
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
    try {
      normalizeInputDatesToIso(nextModel, settings.dateFormat);
    } catch (error) {
      const msg = error instanceof Error ? error.message : 'Import failed.';
      setStatus(msg);
      showToast(msg, 'error');
      return;
    }
    resetForNewModel(nextModel, importedName.replace(/\.[^.]+$/, '.xlsx'));
    setActiveRunName(null);
    setStatus(`Imported ${importedName}`);
    showToast(`Imported ${importedName}`, 'success');
  };
  const handlePypsaIoExport = (kind: PypsaExportKind, exportOptions: Record<string, unknown>) =>
    exportViaBackend(EXPORT_ENDPOINT[kind], `${projectBaseName(filename)}${kind === 'pypsa-excel' ? '_pypsa.xlsx' : '_pypsa_csv.zip'}`, exportOptions);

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
      const { exportModelAsCsvFolderZip } = await use('editor.csvFolder')();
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
      const { importCsvFolderZip } = await use('editor.csvFolder')();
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

  return {
    pypsaIoOpen, setPypsaIoOpen, csvFolderImportInputRef, netcdfImportInputRef, hdf5ImportInputRef, handlePypsaIoImported, handlePypsaIoExport,
    handleExportNetcdf, handleExportHdf5, handleImportNetcdf, handleImportHdf5, handleExportCsvFolder, handleImportCsvFolder,
  };
}
