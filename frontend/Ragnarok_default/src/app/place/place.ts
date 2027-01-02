/**
 * What a page can know of the place it works in, for the few things that differ in a case of a Flow.
 *
 * A page needs none of it to work on a case: its session and its settings are those of the copy already (`session.ts`). It is for
 *   - an edit that the page holds until its own Save: `usePlaceDraft` hands it to the window, which writes it before it takes the edits over;
 *   - the mark beside an input that differs from the project (`TakeBack`): `inCase.base` are the rows it is seen against.
 */
import { useEffect, useRef } from 'react';
import type { GridRow } from 'app/types';
import { writeOnLeaving } from './frame';
import { IN_CASE, PLACE_SESSION } from './session';

/** An edit that a page holds. `write` sends it and throws with the reason where the server refuses it. */
export interface PlaceDraft { changed: boolean; write: () => Promise<unknown> }

/** What the window lays on the element of the frame before the page starts. */
export interface FrameOfCase { caseName?: string; caseBase?: Record<string, GridRow[]> }
const frame = (): FrameOfCase => (window.frameElement ?? {}) as unknown as FrameOfCase;

export interface CasePlace {
  readonly name: string;
  /** What the differences of the case are seen against: the rows of the project, or those that the case keeps. */
  base: (sheet: string) => GridRow[];
}

export interface Place {
  sessionId: string;
  inCase: CasePlace | null;
}

const PLACE: Place = {
  sessionId: PLACE_SESSION,
  inCase: IN_CASE ? { get name() { return frame().caseName ?? ''; }, base: (sheet) => frame().caseBase?.[sheet] ?? [] } : null,
};
export const usePlace = (): Place => PLACE;

const drafts = new Map<object, () => PlaceDraft>();
/** The drafts that the open pages hold now. */
export const openDrafts = (): PlaceDraft[] => Array.from(drafts.values()).map((held) => held()).filter((d) => d.changed);

/** Say what this page holds and has not written yet, so that it is written when the window of a case is saved, and when the page is left there. Nothing happens in the project. */
export function usePlaceDraft(changed: boolean, write: () => Promise<unknown>): void {
  const held = useRef<PlaceDraft>({ changed, write });
  held.current = { changed, write };
  useEffect(() => {
    if (!IN_CASE) return undefined;
    const key = {};
    drafts.set(key, () => held.current);
    return () => {
      drafts.delete(key);
      if (held.current.changed) writeOnLeaving(held.current.write);
    };
  }, []);
}
