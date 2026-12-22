/**
 * The project's app state: every setting the browser holds travels with the project.
 *
 * The rule: all app settings — Settings (incl. enabled modules), each module's options,
 * plugin configs, the live run controls and view state — are saved in the project and
 * restored exactly when it is opened. They are the app's `localStorage` key -> string
 * pairs, stored verbatim in the project's `_app_state` table (`docs/project-file.md`).
 *
 * How:
 * - capture: every `localStorage` write is observed; a debounced PUT stores the whole
 *   project set (`PUT /api/session/app-state`). Nothing per module, so a new module's
 *   keys travel without code here.
 * - restore at boot: before React renders, `restoreAtBoot` writes the project's set into
 *   `localStorage`, so every component reads the project's values on first mount.
 * - restore on open: after a different project is loaded, `adoptProjectAppState` applies
 *   its set and reloads once (components read their settings when they mount). A project
 *   with no settings of its own takes the current ones.
 *
 * Out of the project (`isProjectKey`): secrets (API keys), caches and build markers, which plug-in code this
 * browser may run (a project must not allow its own code) and the learner's training / tour progress
 * (opening a tutorial's project must not roll it back).
 *
 * Installed frontend plug-ins travel too. A project saved before they did has no such key: it keeps the ones in
 * the browser and takes them with the next write.
 */
import { API_BASE } from 'lib/constants';
import { DEFAULT_SESSION_ID } from 'features/core/session/api/session';

import { INSTALLED_KEY, TRUST_KEY } from 'features/core/extensions/logic/trust';
import { reloadPage } from './reload';

export type AppState = Record<string, string>;

/** Sheet name of the app state when it travels inside a model or workbook (the server takes it out). */
export const APP_STATE_SHEET = 'RAGNAROK_AppState';

/** Sheets the server folds into the project's settings (or, README, a template's instructions): never sheets of
 *  the editor's model, or a later resync would apply a stale copy again. */
export const SETTINGS_SHEETS = [APP_STATE_SHEET, 'RAGNAROK_RunSettings', 'README'];

/** `model` without the settings sheets: settings are not sheets of the editor's model. */
export function withoutAppStateSheet<M extends object>(model: M): M {
  if (!SETTINGS_SHEETS.some((sheet) => sheet in model)) return model;
  const rest = { ...(model as Record<string, unknown>) };
  for (const sheet of SETTINGS_SHEETS) delete rest[sheet];
  return rest as M;
}

const INCLUDE_PREFIXES = ['ragnarok:', 'ragnarok.', 'ui:', 'pypsa.', 'project_ragnarok_settings'];
const EXCLUDE_PREFIXES = [
  'ragnarok:build-id',
  'ragnarok:config:',
  'ragnarok:secret:',
  'ragnarok:training:',
  'ragnarok:tour:',
  TRUST_KEY,
  'project_ragnarok_settings:migrated_',
];

/** True when `key` is a project setting (travels with the project). */
export function isProjectKey(key: string): boolean {
  if (!INCLUDE_PREFIXES.some((p) => key.startsWith(p))) return false;
  return !EXCLUDE_PREFIXES.some((p) => key.startsWith(p));
}

/** Settings that their screen takes in while it is open: an agent's change of only these needs no reload. The fields that hold
 *  them must listen to `APP_STATE_LIVE_EVENT` (`usePersistedState` does). */
const LIVE_PREFIXES = ['ragnarok:chain:', INSTALLED_KEY];

/** Window event after such a change; `detail` = the changed keys. */
export const APP_STATE_LIVE_EVENT = 'ragnarok-app-state-live';

/** Window event after this browser stored settings in the project; `detail` = the keys. */
export const APP_STATE_SAVED_EVENT = 'ragnarok-app-state-saved';

function storage(): Storage | null {
  try {
    return window.localStorage;
  } catch {
    return null;
  }
}

/** Project values the browser refused to store (its storage is full), such as a large plug-in. They are used from
 *  here, and stay in the project: without this the next write would replace them with the browser's older value. */
const refused = new Map<string, string>();

/** A project setting as this browser holds it. */
export function appStateValue(key: string): string | null {
  return refused.get(key) ?? storage()?.getItem(key) ?? null;
}

/** The project settings currently in this browser. */
export function snapshotAppState(): AppState {
  const out: AppState = Object.fromEntries(refused);
  const ls = storage();
  if (!ls) return out;
  for (let i = 0; i < ls.length; i += 1) {
    const key = ls.key(i);
    if (key && isProjectKey(key) && !refused.has(key)) {
      const value = ls.getItem(key);
      if (value !== null) out[key] = value;
    }
  }
  return out;
}

export function sameAppState(a: AppState, b: AppState): boolean {
  const ka = Object.keys(a);
  if (ka.length !== Object.keys(b).length) return false;
  return ka.every((k) => b[k] === a[k]);
}

/** Make `state` the browser's project settings exactly (keys it lacks are removed, but for installed plug-ins:
 *  a state without that key was saved before they were part of a project). */
export function applyAppState(state: AppState): void {
  const ls = storage();
  if (!ls) return;
  muted += 1;
  try {
    const current = Object.keys(snapshotAppState());
    for (const key of current) {
      if (key in state || key === INSTALLED_KEY) continue;
      refused.delete(key);
      ls.removeItem(key);
    }
    for (const [key, value] of Object.entries(state)) {
      if (!isProjectKey(key)) continue;
      try {
        ls.setItem(key, value);
        refused.delete(key);
      } catch {
        refused.set(key, value);
      }
    }
  } finally {
    muted -= 1;
  }
}

// ── server I/O ──────────────────────────────────────────────────────────────────

const url = (sessionId: string) => `${API_BASE}/api/session/app-state?session_id=${encodeURIComponent(sessionId)}`;

/** The project's settings; `null` when no project is loaded. */
export async function fetchAppState(sessionId: string = DEFAULT_SESSION_ID): Promise<AppState | null> {
  const resp = await fetch(url(sessionId));
  if (!resp.ok) throw new Error(`app-state ${resp.status}`);
  const body = (await resp.json()) as { state: AppState | null };
  return body.state;
}

/** Store settings into the project: `replace` the whole set, or merge these keys (`null` removes one).
 *  Resolves false when no project is loaded. */
export async function pushAppState(
  state: Record<string, string | null>,
  replace: boolean,
  sessionId: string = DEFAULT_SESSION_ID,
): Promise<boolean> {
  const resp = await fetch(`${API_BASE}/api/session/app-state`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ sessionId, state, replace, source: 'browser' }),
  });
  return resp.ok;
}

/** The keys `next` changed against `base` (`null` = removed). */
export function diffAppState(base: AppState, next: AppState): Record<string, string | null> {
  const out: Record<string, string | null> = {};
  for (const [key, value] of Object.entries(next)) if (base[key] !== value) out[key] = value;
  for (const key of Object.keys(base)) if (!(key in next)) out[key] = null;
  return out;
}

// ── capture (every localStorage write -> debounced PUT) ─────────────────────────

const PUSH_DEBOUNCE_MS = 600;
let armed = false;
let muted = 0;
let timer: number | undefined;
let lastPushed: AppState | null = null;

function schedulePush(): void {
  if (!armed || muted > 0) return;
  if (timer !== undefined) window.clearTimeout(timer);
  timer = window.setTimeout(() => {
    timer = undefined;
    if (!armed) return;
    const state = snapshotAppState();
    // Only what THIS browser changed is sent (merged), so a setting another writer (an agent) changed in
    // the meantime is never overwritten by this browser's older copy. The first write of a project that
    // holds no settings yet stores the whole set.
    const base = lastPushed;
    const changes = base ? diffAppState(base, state) : state;
    if (base && Object.keys(changes).length === 0) return;
    void pushAppState(changes, base === null).then((ok) => {
      if (!ok) return;
      lastPushed = state;
      window.dispatchEvent(new CustomEvent<string[]>(APP_STATE_SAVED_EVENT, { detail: Object.keys(changes) }));
    }).catch(() => undefined);
  }, PUSH_DEBOUNCE_MS);
}

let installed = false;
/** Observe `localStorage` writes (idempotent). */
export function installAppStateCapture(): void {
  if (installed) return;
  const ls = storage();
  if (!ls) return;
  installed = true;
  const proto = Object.getPrototypeOf(ls) as Storage;
  const setItem = proto.setItem;
  const removeItem = proto.removeItem;
  proto.setItem = function patchedSetItem(this: Storage, key: string, value: string) {
    setItem.call(this, key, value);
    if (this === ls) refused.delete(key);
    if (this === ls && isProjectKey(key)) schedulePush();
  };
  proto.removeItem = function patchedRemoveItem(this: Storage, key: string) {
    removeItem.call(this, key);
    if (this === ls) refused.delete(key);
    if (this === ls && isProjectKey(key)) schedulePush();
  };
}

/** Start writing settings into the project (after it is known which project's they are). */
export function armAppStateCapture(knownState: AppState | null): void {
  lastPushed = knownState;
  armed = true;
  schedulePush();
}

/** Stop writing: a different project is being loaded and its settings are not adopted yet. */
export function disarmAppStateCapture(): void {
  armed = false;
  if (timer !== undefined) window.clearTimeout(timer);
  timer = undefined;
}

// ── restore ─────────────────────────────────────────────────────────────────────

/** Before the first render: make the project's settings the browser's. Never throws. */
export async function restoreAtBoot(
  tooLate: () => boolean = () => false,
  sessionId: string = DEFAULT_SESSION_ID,
): Promise<void> {
  installAppStateCapture();
  let state: AppState | null = null;
  try {
    state = await fetchAppState(sessionId);
  } catch {
    return; // backend unreachable: the app boots on the browser's own values and does not write
  }
  // The app already rendered without waiting: leave it; the boot rehydrate's adoptProjectAppState applies them.
  if (tooLate()) return;
  if (state && Object.keys(state).length > 0 && !sameAppState(state, snapshotAppState())) applyAppState(state);
  // A project with no settings yet (state {}) takes the browser's; with no project (null) nothing is written
  // until one is loaded (adoptProjectAppState arms it then).
  if (state !== null) armAppStateCapture(Object.keys(state).length > 0 ? state : null);
}

/**
 * After a project was loaded into the session (or an agent changed its settings): adopt them. Returns true
 * when they differ from the screen's: the page reloads to apply them, or with `reload: false` waits for the
 * person to reload (the reload never asks, so nothing waits on a person unless asked to).
 *
 * The project's settings are compared with the set this browser last synced with the project, NOT with
 * `localStorage`: the app itself writes view state while it mounts, and comparing with that would reload
 * every time (a loop). Only a different project, or a change made elsewhere, reloads.
 */
export async function adoptProjectAppState(
  sessionId: string = DEFAULT_SESSION_ID,
  opts: { reload?: boolean } = {},
): Promise<boolean> {
  disarmAppStateCapture();
  let state: AppState | null;
  try {
    state = await fetchAppState(sessionId);
  } catch {
    if (lastPushed) armAppStateCapture(lastPushed);
    return false;
  }
  if (state === null) return false; // no project: nothing to write into
  if (Object.keys(state).length === 0) {
    armAppStateCapture(null); // the project carries no settings: it takes the current ones
    return false;
  }
  const baseline = lastPushed ?? snapshotAppState();
  if (sameAppState(state, baseline)) {
    takeAdoptedMarker(); // a reload for these settings, if any, is done
    armAppStateCapture(baseline); // the same project as this browser's: keep syncing local changes into it
    return false;
  }
  const changed = diffAppState(baseline, state);
  const keys = Object.keys(changed);
  if (opts.reload === false && keys.every((key) => LIVE_PREFIXES.some((p) => key.startsWith(p)))) {
    const next = snapshotAppState(); // what this browser changed and has not sent yet stays, and is sent
    for (const key of keys) {
      const value = changed[key];
      if (value === null) delete next[key];
      else next[key] = value;
    }
    applyAppState(next);
    armAppStateCapture(state);
    window.dispatchEvent(new CustomEvent<string[]>(APP_STATE_LIVE_EVENT, { detail: keys }));
    return false;
  }
  // This page was reloaded to apply exactly these settings: never reload for them again. The app writes view
  // state while it mounts, and the module-level baseline is gone after a reload, so comparing with
  // `localStorage` alone found a "difference" every time and reloaded two or three times in a row.
  const fingerprint = appStateFingerprint(state);
  if (takeAdoptedMarker() === fingerprint) {
    applyAppState({ ...snapshotAppState(), ...state });
    armAppStateCapture(state);
    return false;
  }
  applyAppState(state);
  lastPushed = state;
  setAdoptedMarker(fingerprint);
  // `reload: false` (an agent changed the settings): the person reloads when it suits them. Writing stays off
  // until then, so the screen's older values are never pushed over the project's new ones.
  if (opts.reload !== false) reloadPage();
  return true;
}

/** A short stable fingerprint of a settings set (order-independent). */
export function appStateFingerprint(state: AppState): string {
  const text = Object.keys(state).sort().map((k) => `${k}\u0000${state[k]}`).join('\u0001');
  let h = 5381;
  for (let i = 0; i < text.length; i += 1) h = ((h * 33) ^ text.charCodeAt(i)) >>> 0;
  return `${Object.keys(state).length}:${text.length}:${h.toString(36)}`;
}

const ADOPTED_MARKER = 'ragnarok:appstate-adopted';

function setAdoptedMarker(fingerprint: string): void {
  try { window.sessionStorage.setItem(ADOPTED_MARKER, fingerprint); } catch { /* private mode: at worst one extra reload */ }
}

function takeAdoptedMarker(): string | null {
  try {
    const value = window.sessionStorage.getItem(ADOPTED_MARKER);
    window.sessionStorage.removeItem(ADOPTED_MARKER);
    return value;
  } catch {
    return null;
  }
}
