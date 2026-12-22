import { ChangeEvent, useRef, useState } from 'react';
import { DEFAULT_SESSION_ID, getSessionFullModel } from 'features/core/session/api/session';
import type { ModelLoad } from 'features/core/session/useModelLoad';
import type { WorkingModel } from 'features/core/session/useWorkingModel';
import type { AppSettings } from 'features/core/settings/logic/types';
import { projectBaseName } from 'features/model/project_file/files';
import { countComponentRows, withSessionSeries } from 'features/model/workbook/logic/sheets';
import { dslToSpecs } from 'features/modules/constraints/logic/dsl';
import type { ShownRun } from 'features/results/useShownRun';
import type { RunControls } from 'features/run/scenarios/useRunControls';
import type { Scenarios } from 'features/run/scenarios/useScenarios';
import type { OpenRun } from 'features/run/store/useOpenRun';
import type { StoredRuns } from 'features/run/store/useStoredRuns';
import { API_BASE } from 'lib/constants';
import { WorkbookModel, WorkspaceTab } from 'lib/types';
import { normalizeInputDatesToIso } from 'lib/workbook/workbook';
import { useToast } from 'shared/components/Toast';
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
      const { exportModelAsCsvFolderZip } = await import('features/model/workbook/logic/csvFolder');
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
      const { importCsvFolderZip } = await import('features/model/workbook/logic/csvFolder');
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
