/**
 * The switch of the experimental functions (Settings > Project defaults), for a part of a page that calls one on its own.
 * The server refuses the routes of an experimental function while the switch is off, so such a part skips its call or is not shown.
 */
import { createContext, useContext, useEffect } from 'react';
import { flushAppState } from 'app/project_settings/logic/appState';

export const ExperimentalSwitch = createContext(true);

export const useExperimentalSwitch = (): boolean => useContext(ExperimentalSwitch);

/** The server answers by the switch of the project, so it learns of a change at once. */
export function useTellServer(on: boolean): void {
  useEffect(() => { void flushAppState(); }, [on]);
}

/** What such a part says instead of the answer of the server. */
export const SWITCHED_OFF = 'This is an experimental function, and they are off in this project. Turn on Settings > Project defaults > Experimental functions to use it.';
