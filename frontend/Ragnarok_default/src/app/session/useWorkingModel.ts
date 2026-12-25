import { useCallback, useEffect, useRef, useState } from 'react';
import { readLimit } from 'app/project_settings/logic/limits';
import type { AppSettings } from 'app/project_settings/logic/types';
import { SheetName, WorkbookModel, WorkspaceTab } from 'app/types';
import { createEmptyWorkbook, normalizeInputDatesToIso } from 'app/workbook/workbook';
import { useToast } from 'app/components/Toast';
import { getSessionMeta, patchSheet, putStaticModel, seriesSheetCounts } from './api/session';
import type { SheetEditOp } from './api/session';
import { mayPushStaticResync } from './api/sessionAdoption';

/** The model on the screen, its undo history, and how its edits reach the backend session. */
export function useWorkingModel({ settings, tab }: { settings: AppSettings; tab: WorkspaceTab }) {
  const { showToast } = useToast();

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
    (sheet: SheetName, ops: SheetEditOp[]): Promise<void> => {
      // On any failure (e.g. the sheet has no session table yet) fall back to a
      // full static merge so the backend can never silently drift from the UI.
      return patchSheet(String(sheet), ops).then(() => undefined, () => requestStaticResync());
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

  // Temporal sheet name → row count in the backend session. Time-series sheets
  // are stripped from the in-memory model (held server-side, paged on demand),
  // so this is what makes them visible + selectable in the Model tree. Set from
  // the loaded model's own series, and refreshed from the session after a
  // backend-plugin build (which rehydrates the editor static-only).
  const [sessionSeriesCounts, setSessionSeriesCounts] = useState<Record<string, number>>({});

  const prepareModelForBackend = useCallback((source: WorkbookModel): WorkbookModel => {
    const cloned = structuredClone(source);
    normalizeInputDatesToIso(cloned, settings.dateFormat, true); // the server names what it cannot read
    return cloned;
  }, [settings.dateFormat]);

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

  // Server-side visible actions (model-check fixes, Forge clean-ups) read the SESSION workbook: push the browser's working
  // model first, and pull the session back after the server wrote sheets (reloadSessionModel).
  // A screen that syncs as it opens (Chain) can be the first one after a reload. Until the boot check is done the model here is the empty default
  // one, and sending it would empty every sheet of the project: wait, then send what the check adopted.
  const [bootDone] = useState(() => {
    let resolve: () => void = () => undefined;
    const promise = new Promise<void>((done) => { resolve = done; });
    return { promise, resolve };
  });
  useEffect(() => { if (sessionBootChecked) bootDone.resolve(); }, [sessionBootChecked, bootDone]);
  const handleSessionSync = useCallback(
    async () => {
      await bootDone.promise;
      await putStaticModel(prepareModelForBackend(modelRef.current));
    },
    [bootDone, prepareModelForBackend],
  );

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

  return {
    model, setModel, modelRef, clearHistory, pushHistory, requestStaticResync, pushStaticOps, trackModelPush, modelPushesInFlight, modelPushRef,
    userLoadedRef, sessionBootChecked, setSessionBootChecked, adoptedAtTickRef, staticResyncTickRef, prepareModelForBackend, sessionSeriesCounts,
    setSessionSeriesCounts, refreshSeriesCounts, handleSessionSync,
  };
}

export type WorkingModel = ReturnType<typeof useWorkingModel>;
