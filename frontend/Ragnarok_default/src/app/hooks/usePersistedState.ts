import { Dispatch, SetStateAction, useEffect, useRef, useState } from 'react';

import { IN_CASE } from 'app/place/session';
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
 */
export function usePersistedState<T>(
  key: string,
  initial: T,
  /** When defined, wins over the stored value on first run (e.g. a URL parameter). */
  override?: T,
): [T, Dispatch<SetStateAction<T>>] {
  const [value, setValue] = useState<T>(() => (override !== undefined ? override : read(key, initial)));
  const initialRef = useRef(initial);
  initialRef.current = initial;
  // Someone else (an agent) changed the stored value, and it may be taken in without a reload.
  useEffect(() => {
    const take = (event: Event) => {
      if ((event as CustomEvent<string[]>).detail.includes(key)) setValue(read(key, initialRef.current));
    };
    window.addEventListener(APP_STATE_LIVE_EVENT, take);
    return () => window.removeEventListener(APP_STATE_LIVE_EVENT, take);
  }, [key]);
  useEffect(() => {
    try {
      // In a case the default of a page that was only opened is no edit, so it is not stored.
      if (IN_CASE && value === initialRef.current && window.localStorage.getItem(key) === null) return;
      window.localStorage.setItem(key, JSON.stringify(value));
    } catch {
      /* quota or privacy mode — ignore */
    }
  }, [key, value]);
  return [value, setValue];
}
