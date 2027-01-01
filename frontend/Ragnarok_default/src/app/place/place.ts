/**
 * The place where a page reads and writes: the project, or a case of a Flow.
 *
 * A page of a module reads its model and its settings from its props and writes to a session on the server. In a case both are those of a working copy
 * (`run/flow/cases/CaseWindow.tsx`), so the page does the same and the project is not touched. What a page needs of it:
 *   - `usePlace().sessionId` in every request that names a session;
 *   - `usePlaceDraft` for an edit that the page holds until Save: in a case there is no Save of the page, the window writes it;
 *   - `usePlace().inCase` for what only the project has, and for what the case differs in (`base`).
 */
import { createContext, useContext, useEffect, useRef } from 'react';
import type { GridRow } from 'app/types';
import { DEFAULT_SESSION_ID } from 'app/session/api/session';

/** An edit that a page holds. `write` sends it and throws with the reason where the server refuses it. */
export interface PlaceDraft { changed: boolean; write: () => Promise<unknown> }

export interface CasePlace {
  name: string;
  /** What the differences of the case are seen against: the rows of the project, or those that the case keeps. */
  base: (sheet: string) => GridRow[];
  /** What the screen remembers while the window is open, such as the open tab. It is not written into the project. */
  memory: Map<string, unknown>;
  drafts: Map<object, () => PlaceDraft>;
  /** Show every cell of one row of the model, to edit it. */
  openRow: (sheet: string, name: string) => void;
}

export interface Place {
  sessionId: string;
  inCase: CasePlace | null;
}

const PROJECT: Place = { sessionId: DEFAULT_SESSION_ID, inCase: null };
const PlaceContext = createContext<Place>(PROJECT);

export const PlaceProvider = PlaceContext.Provider;
export const usePlace = (): Place => useContext(PlaceContext);

/** Say what this page holds and has not written yet, so that the window of a case can write it before it is left. Nothing happens in the project. */
export function usePlaceDraft(changed: boolean, write: () => Promise<unknown>): void {
  const { inCase } = usePlace();
  const held = useRef<PlaceDraft>({ changed, write });
  held.current = { changed, write };
  useEffect(() => {
    if (!inCase) return undefined;
    const key = {};
    inCase.drafts.set(key, () => held.current);
    return () => { inCase.drafts.delete(key); };
  }, [inCase]);
}
