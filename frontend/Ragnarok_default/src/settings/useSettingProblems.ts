/** React side of `logic/settingProblems.ts`. */
import { useEffect, useSyncExternalStore } from 'react';
import { SESSION_MODEL_SAVED_EVENT } from 'app/session/api/session';
import { CONTROLS_STORAGE_KEY } from 'app/session/logic/sessionStore';
import { SETTINGS_CONFIG } from 'app/constants';
import { APP_STATE_SAVED_EVENT } from '../app/project_settings/logic/appState';
import { refreshSettingProblems, settingProblems, type SettingProblem, subscribeSettingProblems } from './logic/settingProblems';

export function useSettingProblems(): SettingProblem[] {
  return useSyncExternalStore(subscribeSettingProblems, settingProblems);
}

/** Mounted once, in the app: keeps the list up to date. */
export function useSettingProblemsSync(): void {
  useEffect(() => {
    const onSettings = (event: Event) => {
      const keys = (event as CustomEvent<string[]>).detail;
      if (keys.includes(CONTROLS_STORAGE_KEY) || keys.includes(SETTINGS_CONFIG.storageKey)) void refreshSettingProblems();
    };
    const onModel = () => { void refreshSettingProblems(); };
    onModel();
    window.addEventListener(APP_STATE_SAVED_EVENT, onSettings);
    window.addEventListener(SESSION_MODEL_SAVED_EVENT, onModel);
    return () => {
      window.removeEventListener(APP_STATE_SAVED_EVENT, onSettings);
      window.removeEventListener(SESSION_MODEL_SAVED_EVENT, onModel);
    };
  }, []);
}
