/** The app as the frame of a case: it says when it is open, and hands its edits to the copy when the window asks. */
import { useEffect, useRef } from 'react';
import { flushAppState } from 'app/project_settings/logic/appState';
import type { WorkingModel } from 'app/session/useWorkingModel';
import { functionOfTab } from 'app/shell/tabs/registry';
import { allWritten, taken, tellWindow } from './frame';
import { openDrafts } from './place';
import { IN_CASE } from './session';

/** Longer than any page waits after an edit before it sends it (the longest: 500 ms, the assets of Climate risk). */
const LAST_EDIT_MS = 550;
const wait = (ms: number) => new Promise<void>((done) => { window.setTimeout(done, ms); });

/** What the window calls in the frame (`frame.contentWindow.ragnarokCase`). */
export interface CaseFrame {
  /** Everything edited so far is in the copy. Throws with the reason where the server does not take it. */
  flush: () => Promise<void>;
  /** An open page holds an edit that is not written. */
  hasDraft: () => boolean;
  /** Show the page of a function. */
  open: (functionId: string) => void;
}
declare global { interface Window { ragnarokCase?: CaseFrame } }

export function useCaseFrame({ workingModel, tab, openFunction }: { workingModel: WorkingModel; tab: string; openFunction: (id: string) => void }): void {
  const now = useRef({ workingModel, openFunction });
  now.current = { workingModel, openFunction };
  const { sessionBootChecked } = workingModel;

  useEffect(() => {
    if (!IN_CASE) return undefined;
    const flush = async () => {
      (document.activeElement as HTMLElement | null)?.blur?.(); // a field may hand on its value only when it is left
      await wait(LAST_EDIT_MS);
      await allWritten();
      if (!(await now.current.workingModel.modelPushRef.current)) throw new Error('The model did not reach the copy of this case.');
      await now.current.workingModel.handleSessionSync();
      // after the model of the app: a page writes past it, and what it wrote must not be replaced by the older model
      for (const draft of openDrafts()) await taken(draft.write);
      await flushAppState();
      await allWritten();
    };
    window.ragnarokCase = { flush, hasDraft: () => openDrafts().length > 0, open: (id) => now.current.openFunction(id) };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !e.defaultPrevented && !document.querySelector('.modal-backdrop, [role="dialog"]')) tellWindow({ what: 'escape' });
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);
  useEffect(() => {
    if (!IN_CASE || !sessionBootChecked) return;
    window.ragnarokCase!.flush().then(() => tellWindow({ what: 'ready' }), (e) => tellWindow({ what: 'failed', text: e instanceof Error ? e.message : String(e) }));
  }, [sessionBootChecked]);
  useEffect(() => { if (IN_CASE) tellWindow({ what: 'page', functionId: functionOfTab(tab)?.id ?? null }); }, [tab]);
}
