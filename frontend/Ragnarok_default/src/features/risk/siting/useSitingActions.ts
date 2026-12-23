import { useCallback } from 'react';
import type { WorkspaceTab } from 'lib/types';

/** The way into Siting from Screening. */
export function useSitingActions({ setTab }: { setTab: (tab: WorkspaceTab) => void }) {
  /** The ticked sites are a potential by now; Siting opens on it. Nothing in the model changes. */
  const handleOpenInSiting = useCallback((potentialId: string) => {
    window.localStorage.setItem('ui:siting:potential', JSON.stringify(potentialId));
    setTab('Siting');
  }, [setTab]);
  return { handleOpenInSiting };
}
