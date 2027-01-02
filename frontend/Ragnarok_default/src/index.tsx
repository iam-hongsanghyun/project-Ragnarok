import 'app/place/frame'; // first: in the frame of a case it replaces the stores that other files read while they load
import React from 'react';
import ReactDOM from 'react-dom/client';
import './index.css';
import App from './App';
import { ConfigBootstrap } from './ConfigBootstrap';
import { allOf } from 'app/register/register';
import { restoreAtBoot } from 'app/project_settings/logic/appState';

/**
 * Wipe stale, build-coupled state when the bundle ID changes.
 *
 * `REACT_APP_BUILD_ID` is baked at compile time (see `package.json`):
 *   • `npm start`  → `dev-<unix-seconds>`   (changes every dev-server boot)
 *   • `npm run build` → `v<pkg.version>-<unix-seconds>` (changes per build)
 *
 * On every page load the client compares the running bundle's ID to the
 * ID it last persisted. A mismatch means the user is on a fresh build —
 * we clear DERIVED / VOLATILE state (grid layout, view selection, the
 * cached config bundle) so the new code starts from clean defaults and
 * lands on the Welcome tab.
 *
 * CRITICAL: we must NOT wipe USER-OWNED CONTENT — things the user
 * explicitly created or installed and expects to persist until they
 * remove them. Installed plugins and BYOK API keys are the prime
 * examples: before this guard, every dev-server restart minted a new
 * build_id and silently uninstalled every plugin and erased every saved
 * API key (`ragnarok:secret:*`), so users had to re-enter keys on each
 * restart. The PRESERVE list below protects both. (API keys live only in
 * this browser's localStorage — a local, never-committed store — and are
 * still wiped by the explicit "Clear cache" button.)
 *
 * `project_ragnarok_settings` is reset on a build change too (see WIPE_KEYS): app
 * settings are derived from the app's *current* defaults, so a new build /
 * restart / deploy must re-sync them — a value cached in one browser must
 * never pin a stale default (e.g. an old solver method) over a changed one.
 * That keeps the tool web-based rather than hostage to one browser's history.
 * Installed plugins are user-owned, not settings, and survive.
 */
const BUILD_ID = process.env.REACT_APP_BUILD_ID || 'untagged';
const BUILD_ID_KEY = 'ragnarok:build-id';

// Wiped on a build change (derived / volatile state only — grid layout, view
// selection, cached results). NOT user preferences.
const WIPE_PREFIXES = ['pypsa.', 'ragnarok:', 'ui:'];
// No exact keys are wiped on a build change. App settings (`project_ragnarok_settings`)
// used to be reset here to re-sync to defaults, but that meant every dev-server
// restart / deploy silently discarded the user's settings — so they persist
// now. New default fields are still picked up because `loadSettings` merges each
// field with the current default (`parsed.x ?? DEFAULTS.x`), and the one-off
// solver-method migration handles the only stale-default case.
const WIPE_KEYS: string[] = [];
// Never wiped — user-owned content that persists until explicitly removed
// (installed plugins + their configs, BYOK API keys typed into Settings, and the
// learner's tutorial progress - a build change must not reset it).
const PRESERVE_PREFIXES = ['ragnarok:fe-plugins:', 'ragnarok:secret:', 'ragnarok:training:'];

try {
  const stored = window.localStorage.getItem(BUILD_ID_KEY);
  if (stored !== BUILD_ID) {
    const doomed: string[] = [];
    for (let i = 0; i < window.localStorage.length; i += 1) {
      const key = window.localStorage.key(i);
      if (!key) continue;
      if (key === BUILD_ID_KEY) continue;
      if (PRESERVE_PREFIXES.some((p) => key.startsWith(p))) continue;
      if (WIPE_PREFIXES.some((p) => key.startsWith(p)) || WIPE_KEYS.includes(key)) {
        doomed.push(key);
      }
    }
    for (const key of doomed) window.localStorage.removeItem(key);
    window.localStorage.setItem(BUILD_ID_KEY, BUILD_ID);
  }
} catch {
  /* storage unavailable — first-load defaults apply naturally */
}

// Prevent the benign "ResizeObserver loop completed with undelivered
// notifications" error at its source. It fires when a ResizeObserver callback
// (ECharts resizing, grid layout) triggers further layout changes within the
// same observation cycle — harmless, but webpack-dev-server's overlay treats
// it as a fatal runtime error. A listener-based suppressor can't intercept it:
// `error` events dispatch AT window, where listeners run in registration order
// and the dev-server client registers before app code. Deferring every
// ResizeObserver callback to the next animation frame breaks the loop instead,
// so the browser never raises the notification at all.
const NativeResizeObserver = window.ResizeObserver;
if (NativeResizeObserver) {
  window.ResizeObserver = class extends NativeResizeObserver {
    constructor(callback: ResizeObserverCallback) {
      super((entries, observer) => {
        window.requestAnimationFrame(() => callback(entries, observer));
      });
    }
  };
}

// The project's settings become the browser's BEFORE the first render, so every component mounts with the
// project's values (app/project_settings/logic). A slow or absent backend does not hold the app: it boots after the timeout
// on the browser's own values.
const BOOT_RESTORE_TIMEOUT_MS = 4000;
allOf('beforeStart').forEach((step) => step());
let rendered = false;
void Promise.race([
  restoreAtBoot(() => rendered),
  new Promise<void>((resolve) => { window.setTimeout(resolve, BOOT_RESTORE_TIMEOUT_MS); }),
]).finally(() => {
  rendered = true;
  const root = ReactDOM.createRoot(
    document.getElementById('root') as HTMLElement
  );
  root.render(
    <React.StrictMode>
      <ConfigBootstrap>
        <App />
      </ConfigBootstrap>
    </React.StrictMode>
  );
});
