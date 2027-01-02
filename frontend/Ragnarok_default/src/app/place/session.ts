/**
 * The place where this page reads and writes: one session of the server, and the browser's store of the settings that goes with it.
 *
 * Every function takes both from here. Normally they are those of the project. In the window of a case of a Flow (`run/flow/cases`) the app is opened a second time in a
 * frame, on a copy of the project with the case on it: the session is then that of the copy, and the store is one of the frame alone (`frame.ts`). So a page works on a case
 * without knowing it. `app/place/guard.test.ts` holds the function folders to it.
 */

/** `?session=<id>` in the address, else `default`. A host that keeps several sessions side by side (bridge, one per owner) opens the screen on its own. */
export const PLACE_SESSION: string = (() => {
  try {
    return new URLSearchParams(window.location.search).get('session') || 'default';
  } catch {
    return 'default';
  }
})();

/** Session ids of the copies behind the window of a case; the server makes them (`backend/app/session/model_store.py`, `PLACE_PREFIX`). */
const CASE_PREFIX = 'flowcase-';
/** This page is the frame of such a window. */
export const IN_CASE = PLACE_SESSION.startsWith(CASE_PREFIX);

/** The store of the settings (key to text). What is under a prefix of the project is saved with the project, or with the copy. Throws where the browser has none. */
export const placeStorage = (): Storage => window.localStorage;
