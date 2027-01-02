import { useEffect } from 'react';
import type { WorkingModel } from 'app/session/useWorkingModel';
import { isAppLeaving } from 'app/project_settings/logic/reload';
import { IN_CASE } from 'app/place/session';
import { SHEETS } from 'app/constants';

/** Asks before the browser leaves the page while there is a model or a run to lose. */
export function useLeaveGuard({ workingModel, hasJobs }: { workingModel: WorkingModel; hasJobs: boolean }) {
  const { model } = workingModel;

  // Guard against accidental session loss on browser back / forward / refresh /
  // close. The workbook lives only in memory and there is no client-side
  // router, so a stray back-swipe (the macOS trackpad gesture) unloads the app
  // and resets it to the empty Welcome state, orphaning any running solve.
  // While a run is in progress OR a model is loaded, ask the browser to confirm
  // before unloading: clicking "Stay" cancels the navigation and keeps the
  // model and the solve intact. The dialog is browser-native (its wording is
  // fixed by the browser) and only armed when there is work to protect, so the
  // empty Welcome screen never prompts.
  useEffect(() => {
    if (IN_CASE) return undefined; // the window around it asks
    const hasWork =
      hasJobs || SHEETS.some((sheet) => (model[sheet]?.length ?? 0) > 0);
    if (!hasWork) return undefined;
    const onBeforeUnload = (e: BeforeUnloadEvent) => {
      if (isAppLeaving()) return; // the app's own reload or move never waits on a person
      e.preventDefault();
      e.returnValue = ''; // Chrome/Edge require returnValue to be set to prompt.
    };
    window.addEventListener('beforeunload', onBeforeUnload);
    return () => window.removeEventListener('beforeunload', onBeforeUnload);
  }, [hasJobs, model]);
}
