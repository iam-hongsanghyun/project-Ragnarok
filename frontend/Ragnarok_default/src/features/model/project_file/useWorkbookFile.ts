import { ChangeEvent, useCallback, useRef, useState } from 'react';
import { DEFAULT_SESSION_ID } from 'features/core/session/api/session';
import type { ModelLoad } from 'features/core/session/useModelLoad';
import type { WorkingModel } from 'features/core/session/useWorkingModel';
import type { AppSettings } from 'features/core/settings/logic/types';
import { countComponentRows } from 'features/model/workbook/logic/sheets';
import type { RunSubmit } from 'features/run/queue/useRunSubmit';
import type { Scenarios } from 'features/run/scenarios/useScenarios';
import { API_BASE } from 'lib/constants';
import { BrowserFileHandle } from 'lib/types';
import { normalizeInputDatesToIso, parseWorkbook } from 'lib/workbook/workbook';
import { useDialog } from 'shared/components/Dialog';
import { useToast } from 'shared/components/Toast';
import { downloadBytes, XLSX_MEDIA_TYPE } from './files';

/** Open and Save of the input workbook (.xlsx). */
export function useWorkbookFile({
  workingModel, scenarios, modelLoad, runSubmit, settings, setStatus,
}: {
  workingModel: WorkingModel;
  scenarios: Scenarios;
  modelLoad: ModelLoad;
  runSubmit: RunSubmit;
  settings: AppSettings;
  setStatus: (status: string) => void;
}) {
  const { showToast } = useToast();
  const { prompt: promptDialog } = useDialog();
  const { model, prepareModelForBackend } = workingModel;
  const { filename, setFilename } = scenarios;
  const { resetForNewModel } = modelLoad;
  const { buildExportBody } = runSubmit;

  const [fileHandle, setFileHandle] = useState<BrowserFileHandle | null>(null);

  const fileInputRef = useRef<HTMLInputElement | null>(null);

  // No workbook is auto-loaded — the user must explicitly Open a file or
  // Import Project. This avoids surprising the user with someone else's data
  // and keeps assumptions out of the empty starting state.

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

  return {
    setFileHandle, fileInputRef, handleImport, handleOpenWorkbook, saveWorkbook, saveAsWorkbook,
  };
}

export type WorkbookFile = ReturnType<typeof useWorkbookFile>;
