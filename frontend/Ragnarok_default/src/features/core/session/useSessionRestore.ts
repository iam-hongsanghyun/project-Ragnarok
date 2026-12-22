import { useEffect, useRef } from 'react';
import { normalizeRollingConfig } from 'features/run/options/logic/rolling';
import { normalizeSamplingConfig } from 'features/run/options/logic/sampling';
import type { RunControls } from 'features/run/scenarios/useRunControls';
import type { Scenarios } from 'features/run/scenarios/useScenarios';
import { snapshotMaxFromWorkbook } from 'lib/utils/helpers';
import { DEFAULT_SESSION_ID, getSessionFullModel, getSessionMeta, seriesSheetCounts } from './api/session';
import { ADOPTION_SETTLE_MS, sessionHasModel } from './api/sessionAdoption';
import { loadSessionControls, nameFromControls, saveSessionControls, windowOfControls } from './logic/sessionStore';
import type { ModelLoad } from './useModelLoad';
import type { WorkingModel } from './useWorkingModel';

/** Restores the last session when the app starts and saves the run controls as they change. */
export function useSessionRestore({
  workingModel, runControls, scenarios, modelLoad, setStatus,
}: {
  workingModel: WorkingModel;
  runControls: RunControls;
  scenarios: Scenarios;
  modelLoad: ModelLoad;
  setStatus: (status: string) => void;
}) {
  const { userLoadedRef, setSessionBootChecked, adoptedAtTickRef, staticResyncTickRef, setSessionSeriesCounts } = workingModel;
  const {
    snapshotStart, setSnapshotStart, snapshotEnd, setSnapshotEnd, snapshotWeight, setSnapshotWeight, constraints, setConstraints, carbonPrice,
    setCarbonPrice, forceLp, setForceLp, dryRun, setDryRun, pathwayConfig, setPathwayConfig, rollingConfig, setRollingConfig, samplingConfig,
    setSamplingConfig, carbonPriceSchedule, setCarbonPriceSchedule, captureCurrentScenario, applyScenarioConfigs,
  } = runControls;
  const { filename, projectNameRef } = scenarios;
  const { resetForNewModel, presentCostBasisMigration } = modelLoad;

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
        // The project's own name: the restore above, and the server, take these controls only for the project they were set on.
        sessionId: DEFAULT_SESSION_ID, filename: projectNameRef.current || filename, carbonPrice, carbonPriceSchedule,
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
}
