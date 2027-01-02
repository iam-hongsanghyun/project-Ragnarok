import { useCallback, useRef } from 'react';
import { adoptProjectAppState, disarmAppStateCapture, withoutAppStateSheet } from 'app/project_settings/logic/appState';
import { formatCostBasisMigration } from 'app/project_settings/logic/costBasisMigration';
import type { AppSettings } from 'app/project_settings/logic/types';
import { refuseInCase } from 'app/place/frame';
import { WorkbookModel } from 'app/types';
import { stripSeriesSheets } from 'app/workbook/sheets';
import { needsCostBasisMigration, normalizeInputDatesToIso } from 'app/workbook/workbook';
import { useDialog } from 'app/components/Dialog';
import { acknowledgeCostBasisMigration, getSessionFullModel, getSessionMeta, isSeriesSheet, putSessionModel } from './api/session';
import type { CostBasisMigration } from './api/session';
import type { ModelRestore } from './modelRestore';
import type { WorkingModel } from './useWorkingModel';
import { SETTINGS_DEFAULTS } from 'app/constants';

/** Replacing the working model: a new one, the one the session holds, or its static sheets after a change on the server. */
export function useModelLoad({
  workingModel, restore, settings,
}: {
  workingModel: WorkingModel;
  restore: ModelRestore;
  settings: AppSettings;
}) {
  const { alert: alertDialog } = useDialog();
  const { setModel, clearHistory, trackModelPush, userLoadedRef, setSessionSeriesCounts, refreshSeriesCounts } = workingModel;
  const { openModel, refreshModel, projectNameRef } = restore;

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

  const resetForNewModel = useCallback((
    nextModel: WorkbookModel,
    name?: string,
    // pushToSession:false = the model is already in the session (restore/rehydrate).
    // keepRunModes:true = the SAME model was refreshed in place (server-side edit):
    // the user's live run-mode configs stay; otherwise the model's active scenario
    // (or defaults when it carries none) defines them.
    opts?: { pushToSession?: boolean; keepRunModes?: boolean },
  ) => {
    // A model with a name of its own is another model. A tool that reshapes the present one gives none.
    if (name !== undefined && opts?.pushToSession !== false) refuseInCase('it puts another model in the place of this one; open it in the project');
    // Every temporal sheet in the incoming model becomes ISO-`T` with `snapshot` leading, no matter which path it came in
    // through (workbook import, project import, plugin preview, ...). Idempotent. First, because a date that can be read two
    // ways throws and must leave the open project as it is; one that is already in the session stays as it is written.
    normalizeInputDatesToIso(nextModel, settings.dateFormat, opts?.pushToSession === false);
    // A load replaces the working model: nothing before it may be undone.
    clearHistory();
    userLoadedRef.current = true;
    // The browser's settings are about to become this project's (app/project_settings/logic): stop writing them until adopted.
    disarmAppStateCapture();
    // The backend session is the source of truth for the working model. Every
    // load path funnels through here, so mirror the model into the session once
    // per load (not per edit — that per-keystroke full-model serialisation is
    // what spiked the heap). Skip when we are *restoring from* the session on
    // boot (the model is already there).
    // Its name and settings are read by the parts they belong to; they take effect in `apply` below.
    const isRestore = opts?.pushToSession === false;
    const incoming = openModel(nextModel, { name, restored: isRestore, keepRunModes: opts?.keepRunModes === true });
    // Push the FULL (normalised) model to the backend session — the source of
    // truth. Done once per load (not per edit). Skipped when restoring FROM the
    // session on boot (it's already there).
    if (!isRestore) {
      void trackModelPush(putSessionModel(nextModel, {
        filename: incoming.filename,
        scenarioName: incoming.scenarioName,
        // A workbook with Ragnarok's own sheets but no schema stamp is an OLD Ragnarok file: the server
        // migrates it once. A plain PyPSA workbook is already on PyPSA's cost semantics.
        origin: needsCostBasisMigration(nextModel) ? 'legacy' : undefined,
        discountRate: settings.discountRate ?? SETTINGS_DEFAULTS.discountRate,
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
    incoming.apply();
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
    if (isRestore) {
      // A project file or an example is opened under the name of the file; the session may hold it under its own.
      void (async () => {
        const meta = await getSessionMeta().catch(() => null);
        if (meta?.filename) projectNameRef.current = meta.filename;
      })();
    }
  }, [
    clearHistory, userLoadedRef, settings.dateFormat, settings.discountRate, openModel, setSessionSeriesCounts, setModel, projectNameRef,
    trackModelPush, presentCostBasisMigration,
  ]);

  // Reload the editor after a server-side session mutation (retarget/forecast):
  // rehydrate static sheets (incl. snapshots) WITHOUT re-pushing (that would
  // clobber the server's series), and relearn the session's temporal sheets.
  const reloadSessionModel = useCallback(async () => {
    const [saved, meta] = await Promise.all([getSessionFullModel({ staticOnly: true }).catch(() => null), getSessionMeta().catch(() => null)]);
    if (saved) resetForNewModel(saved, meta?.filename ?? undefined, { pushToSession: false, keepRunModes: true });
    await refreshSeriesCounts();
  }, [resetForNewModel, refreshSeriesCounts]);

  // NOTE: there is ONE boot path for rehydrating the editor from a session that
  // already holds a model (`useSessionRestore`). A second
  // mount-time effect used to do the same thing and raced it, each calling
  // resetForNewModel and the loser's controls winning at random.

  // Refresh the browser's static mirror after someone ELSE edited the session (an
  // agent over MCP, or the server for a section that saves its rows itself): swap in the new static sheets but KEEP everything the edit
  // did not touch - results, run window, run-mode configs, scenarios - instead of
  // treating it as a new model load.
  const refreshStaticFromSession = useCallback(async () => {
    const saved = await getSessionFullModel({ staticOnly: true }).catch(() => null);
    if (!saved) return;
    normalizeInputDatesToIso(saved, settings.dateFormat, true);
    setModel(stripSeriesSheets(saved));
    clearHistory();
    userLoadedRef.current = true;
    refreshModel(saved);
    await refreshSeriesCounts();
  }, [
    settings.dateFormat, setModel, clearHistory, userLoadedRef, refreshModel, refreshSeriesCounts,
  ]);
  refreshFromSessionRef.current = refreshStaticFromSession;

  return {
    resetForNewModel, presentCostBasisMigration, reloadSessionModel, refreshStaticFromSession,
  };
}

export type ModelLoad = ReturnType<typeof useModelLoad>;
