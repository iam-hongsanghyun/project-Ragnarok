import { useEffect, useState } from 'react';
import { SERVER_CHANGED_EVENT, subscribeAppStateChanges, subscribeServerChanges } from 'features/core/events/sessionEvents';
import { adoptProjectAppState } from 'features/core/settings/logic/appState';
import { refreshSettingProblems } from 'features/core/settings/logic/settingProblems';
import { useSettingProblemsSync } from 'features/core/settings/useSettingProblems';
import type { Scenarios } from 'features/run/scenarios/useScenarios';
import { useToast } from 'shared/components/Toast';
import { useServerChange } from 'shared/hooks/useServerChange';
import { DEFAULT_SESSION_ID, getSessionMeta } from './api/session';
import type { ModelLoad } from './useModelLoad';
import { useSessionSync } from './useSessionSync';

/** Changes made by someone else (an agent over MCP, another client): model, settings, other sessions. */
export function useOutsideChanges({ scenarios, modelLoad }: { scenarios: Scenarios; modelLoad: ModelLoad }) {
  const { showToast } = useToast();
  const { setFilename } = scenarios;
  const { refreshStaticFromSession } = modelLoad;

  // Someone ELSE changed the session — an agent over MCP, or Bifrost loading a
  // conversation's project. The browser's static workbook is a mirror, and until
  // now nothing refreshed it, so the agent's five buses sat in the session while
  // the Bus grid read 0 rows. Temporal sheets hid the problem by being fetched
  // live, which made it look like a partial write rather than a stale mirror.
  // An agent (MCP set_app_state) changed the project's settings: apply them.
  // The page is not reloaded under the person's hands: the settings are taken into the browser and a Reload
  // button applies them when it suits them. The agent's work never waits on it.
  const [settingsPendingReload, setSettingsPendingReload] = useState(false);
  useEffect(() => subscribeAppStateChanges(() => {
    void adoptProjectAppState(undefined, { reload: false }).then((pending) => {
      if (pending) setSettingsPendingReload(true);
    });
  }), []);
  // Everything else on the server (tab modules, plugins, runs, the queue, module datasets, other
  // sessions): re-broadcast the backend's `server.changed` stream as a window event, which each view
  // that shows that data listens to (`useServerChange`). No reload needed for anything an agent does.
  useEffect(() => subscribeServerChanges((event) => {
    window.dispatchEvent(new CustomEvent(SERVER_CHANGED_EVENT, { detail: event }));
  }), []);

  useSettingProblemsSync();
  useSessionSync((event) => {
    void refreshSettingProblems();
    void (async () => {
      await refreshStaticFromSession();
      if (event.kind === 'model-replace') { // an import brings its own name
        const name = (await getSessionMeta().catch(() => null))?.filename;
        if (name) setFilename(name);
      }
      const what = event.summary || event.kind || 'the model';
      showToast(`Reloaded — ${event.actor === 'agent' ? 'the agent' : 'another client'} changed ${what}`, 'info');
    })();
  });

  // An agent changed the model of ANOTHER session (it works in its own, `bifrost`, by default): say so,
  // once per burst, and where to switch.
  useServerChange(['sessions'], (event) => {
    if (!event.sessionId || event.sessionId === DEFAULT_SESSION_ID || event.actor === 'user') return;
    const who = event.actor === 'agent' ? 'The agent' : 'An MCP client';
    showToast(`${who} changed session "${event.sessionId}" — open it in Settings → Sessions to watch it.`, 'info');
  }, { debounceMs: 1500 });

  return {
    settingsPendingReload, setSettingsPendingReload,
  };
}
