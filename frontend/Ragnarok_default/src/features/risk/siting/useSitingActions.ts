import { useCallback } from 'react';
import { putStaticModel } from 'features/core/session/api/session';
import type { WorkingModel } from 'features/core/session/useWorkingModel';
import type { WorkspaceTab } from 'lib/types';

/** What Siting needs from the app: the browser's edits on the server, and a way in from Screening. */
export function useSitingActions({ workingModel, setTab }: { workingModel: WorkingModel; setTab: (tab: WorkspaceTab) => void }) {
  const { model, prepareModelForBackend } = workingModel;
  const syncModel = useCallback(() => putStaticModel(prepareModelForBackend(model)), [model, prepareModelForBackend]);
  /** The ticked sites are a potential by now; Siting opens on it. Nothing in the model changes. */
  const handleOpenInSiting = useCallback((potentialId: string) => {
    window.localStorage.setItem('ui:siting:potential', JSON.stringify(potentialId));
    setTab('Siting');
  }, [setTab]);
  return { syncModel, handleOpenInSiting };
}
