import { Dispatch, SetStateAction, useEffect, useRef, useState } from 'react';

import { usePlace } from 'app/place/place';
import { APP_STATE_LIVE_EVENT } from 'app/project_settings/logic/appState';

function read<T>(key: string, initial: T): T {
  try {
    const raw = window.localStorage.getItem(key);
    return raw === null ? initial : JSON.parse(raw) as T;
  } catch {
    return initial;
  }
}

/**
 * useState backed by localStorage. Survives view remounts (so a tab's last
 * sub-section sticks when the user navigates away and back) and full page
 * reloads. The key is a string namespace; the initial value is used on the
 * very first run and whenever the stored JSON fails to parse.
 *
 * Keys under a project prefix (`ui:`) are captured into the project file, so a
 * user setting held here is saved and restored with the project. Values must be
 * JSON-serialisable.
 *
 * In a case of a Flow it begins with what the project holds and is then kept with the window, so that looking at a case changes nothing in the project.
 */
export function usePersistedState<T>(
  key: string,
  initial: T,
  /** When defined, wins over the stored value on first run (e.g. a URL parameter). */
  override?: T,
): [T, Dispatch<SetStateAction<T>>] {
  const memory = usePlace().inCase?.memory;
  const [value, setValue] = useState<T>(() => (override !== undefined ? override : memory?.has(key) ? memory.get(key) as T : read(key, initial)));
  const initialRef = useRef(initial);
  initialRef.current = initial;
  // Someone else (an agent) changed the stored value, and it may be taken in without a reload.
  useEffect(() => {
    if (memory) return undefined;
    const take = (event: Event) => {
      if ((event as CustomEvent<string[]>).detail.includes(key)) setValue(read(key, initialRef.current));
    };
    window.addEventListener(APP_STATE_LIVE_EVENT, take);
    return () => window.removeEventListener(APP_STATE_LIVE_EVENT, take);
  }, [key, memory]);
  useEffect(() => {
    if (memory) {
      memory.set(key, value);
      return;
    }
    try {
      window.localStorage.setItem(key, JSON.stringify(value));
    } catch {
      /* quota or privacy mode — ignore */
    }
  }, [key, value, memory]);
  return [value, setValue];
}
