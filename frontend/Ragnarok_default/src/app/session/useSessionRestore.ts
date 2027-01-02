import { useEffect, useRef, useState } from 'react';
import { IN_CASE } from 'app/place/session';
import { snapshotMaxFromWorkbook } from 'app/utils/helpers';
import { DEFAULT_SESSION_ID, getSessionFullModel, getSessionMeta, seriesSheetCounts } from './api/session';
import { ADOPTION_SETTLE_MS, sessionHasModel } from './api/sessionAdoption';
import { loadSessionControls, nameFromControls, saveSessionControls } from './logic/sessionStore';
import type { ModelRestore } from './modelRestore';
import type { ModelLoad } from './useModelLoad';
import type { WorkingModel } from './useWorkingModel';

/** Restores the last session when the app starts and saves the run controls as they change. */
export function useSessionRestore({
  workingModel, restore, modelLoad, setStatus,
}: {
  workingModel: WorkingModel;
  restore: ModelRestore;
  modelLoad: ModelLoad;
  setStatus: (status: string) => void;
}) {
  const { userLoadedRef, setSessionBootChecked, adoptedAtTickRef, staticResyncTickRef, setSessionSeriesCounts } = workingModel;
  const { applyControls, captureControls, filename, projectNameRef } = restore;
  const { resetForNewModel, presentCostBasisMigration } = modelLoad;

  // ── Session persistence (IndexedDB) ─────────────────────────────────────
  // Restore the last working session on load, then auto-save it as it changes,
  // so a plain reload remembers everything (model + carbon library + scenarios
  // + run controls). Only the Clear button wipes it.
  const sessionRestoredRef = useRef(false);
  // In a case the controls are saved once before anything is edited, so that what the app fills in by itself is no edit of the case.
  const [caseRestored, setCaseRestored] = useState(false);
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
            applyControls(controls, { modelSnapshots: snapshotMaxFromWorkbook(savedModel.snapshots), withWindow: windowIsForThisModel });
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
          if (IN_CASE) setCaseRestored(true);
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
        // The project's own name: the restore above, and the server, take these controls only for the project they were set on.
        sessionId: DEFAULT_SESSION_ID, filename: projectNameRef.current || filename,
        ...captureControls(),
        savedAt: Date.now(),
      });
    }, 400);
    return () => window.clearTimeout(id);
    // captureControls is a new function whenever a live control changed, so any of them re-persists.
  }, [filename, projectNameRef, captureControls, caseRestored]);
}
