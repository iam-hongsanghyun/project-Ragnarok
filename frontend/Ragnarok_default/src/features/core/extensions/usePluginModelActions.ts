import { getSessionFullModel, putSessionModel, putStaticModel } from 'features/core/session/api/session';
import type { ModelLoad } from 'features/core/session/useModelLoad';
import type { WorkingModel } from 'features/core/session/useWorkingModel';
import type { Scenarios } from 'features/run/scenarios/useScenarios';
import { WorkbookModel, WorkspaceTab } from 'lib/types';
import { useToast } from 'shared/components/Toast';

/** What a plug-in may do to the working model: build it on the backend, or add sheets to it. */
export function usePluginModelActions({
  workingModel, scenarios, modelLoad, setTab,
}: {
  workingModel: WorkingModel;
  scenarios: Scenarios;
  modelLoad: ModelLoad;
  setTab: (tab: WorkspaceTab) => void;
}) {
  const { showToast } = useToast();
  const { model, setModel, refreshSeriesCounts } = workingModel;
  const { filename } = scenarios;
  const { resetForNewModel } = modelLoad;

  const handleBackendModelBuilt = async (meta: { filename?: string }) => {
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
  };

  const handleMergeSheets = (sheets: Record<string, WorkbookModel[string]>) => {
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
  };

  return {
    handleBackendModelBuilt, handleMergeSheets,
  };
}
