/**
 * Frontend-only plugin host (Phase 3).
 *
 * Plugins run only in the browser and are configured in the Plugins tab. A
 * plugin produces inputs for the model and/or reads the run output — it never
 * communicates with the Ragnarok backend. The Ragnarok frontend is the only
 * thing that talks to the Ragnarok backend.
 *
 * The installed packages are a setting like any other: a `localStorage` key that
 * is saved in the project (`features/core/settings/logic/appState.ts`), so they
 * come back with the project and an agent sees and changes the same list
 * (`/api/session/frontend-plugins`). Code that did not come in through "Install
 * plugin…" here waits for the person's consent (`logic/trust.ts`).
 *
 * A plugin package is a `.zip` containing a `module.json` manifest. No sample
 * plugins are bundled — the user installs their own.
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { unzipSync, strFromU8 } from 'fflate';
import type { InstalledPlugin } from 'features/core/extensions/logic/types';
import { INSTALLED_KEY, isTrusted, trustPlugin } from 'features/core/extensions/logic/trust';
import { APP_STATE_LIVE_EVENT, appStateValue } from 'features/core/settings/logic/appState';

export type { InstalledPlugin } from 'features/core/extensions/logic/types';

const STORE_KEY = INSTALLED_KEY;
const CONFIG_KEY = 'ragnarok:fe-plugins:configs';

function loadJson<T>(key: string, fallback: T): T {
  try {
    const raw = appStateValue(key);
    return raw === null ? fallback : (JSON.parse(raw) as T);
  } catch {
    return fallback;
  }
}
/** Persist to localStorage. Returns false (and announces it) when the browser
 *  refused the write - quota, private mode - so a caller never reports a plugin
 *  or setting as saved when it will be gone after a reload. */
export const STORAGE_ERROR_EVENT = 'ragnarok:storage-error';
function saveJson(key: string, value: unknown): boolean {
  try {
    window.localStorage.setItem(key, JSON.stringify(value));
    return true;
  } catch (err) {
    const reason = err instanceof Error ? err.message : String(err);
    window.dispatchEvent(new CustomEvent(STORAGE_ERROR_EVENT, {
      detail: `Browser storage refused the write (${reason}). Plugin changes will be lost on reload - free space or remove unused plugins.`,
    }));
    return false;
  }
}

// A binary `file` field stores the whole
// upload as a base64 `data:` string (multi-MB); serialising that to localStorage
// on EVERY config edit is what makes "change a number after picking a file"
// crawl. Such values are kept in memory for the session but never persisted —
// re-select the file after a reload.
// Note: an uploaded file value is not part of the project; the user must re-pick it after opening.
function isHeavyValue(v: unknown): boolean {
  return typeof v === 'string' && v.startsWith('data:');
}

/** Drop uploaded files before persisting. */
function slimConfigs(
  configs: Record<string, Record<string, unknown>>,
): Record<string, Record<string, unknown>> {
  const out: Record<string, Record<string, unknown>> = {};
  for (const [id, cfg] of Object.entries(configs)) {
    const slim: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(cfg ?? {})) {
      if (!isHeavyValue(v)) slim[k] = v;
    }
    out[id] = slim;
  }
  return out;
}

function saveConfigs(configs: Record<string, Record<string, unknown>>): void {
  saveJson(CONFIG_KEY, slimConfigs(configs));
}

/** Parse a plugin .zip (manifest + text files) without touching the backend. */
async function parsePackage(file: File): Promise<InstalledPlugin> {
  const buf = new Uint8Array(await file.arrayBuffer());
  const entries = unzipSync(buf);
  // module.json may sit at the root or one directory deep.
  const manifestPath = Object.keys(entries).find((p) => p.replace(/^[^/]+\//, '') === 'module.json' || p === 'module.json');
  if (!manifestPath) throw new Error('Package has no module.json manifest.');
  const prefix = manifestPath.includes('/') ? manifestPath.slice(0, manifestPath.lastIndexOf('/') + 1) : '';
  let manifest: Record<string, unknown>;
  try {
    manifest = JSON.parse(strFromU8(entries[manifestPath])) as Record<string, unknown>;
  } catch {
    throw new Error('module.json is not valid JSON.');
  }
  const id = String(manifest.id ?? '').trim();
  const name = String(manifest.name ?? id).trim();
  if (!id) throw new Error('module.json is missing an "id".');
  // Keep the (text) files under the manifest's directory for later execution.
  const files: Record<string, string> = {};
  for (const [path, bytes] of Object.entries(entries)) {
    if (prefix && !path.startsWith(prefix)) continue;
    const rel = prefix ? path.slice(prefix.length) : path;
    if (!rel || rel.endsWith('/')) continue;
    try { files[rel] = strFromU8(bytes); } catch { /* skip binary */ }
  }
  return {
    id,
    name,
    version: manifest.version ? String(manifest.version) : undefined,
    description: manifest.description ? String(manifest.description) : undefined,
    manifest,
    files,
  };
}

/** Detect whether an uploaded plugin .zip is a BACKEND plugin (has `plugin.py`
 *  or a manifest with `kind:"backend"`) or a FRONTEND plugin (`index.js` /
 *  `module.json`). Used to route the single "Install plugin…" button. Defaults
 *  to 'frontend' when ambiguous. */
export async function peekPackageKind(file: File): Promise<'backend' | 'frontend'> {
  try {
    const entries = unzipSync(new Uint8Array(await file.arrayBuffer()));
    const names = Object.keys(entries);
    const base = (p: string) => p.replace(/^.*\//, '');
    if (names.some((p) => base(p) === 'plugin.py')) return 'backend';
    const manifestPath = names.find((p) => base(p) === 'manifest.json');
    if (manifestPath) {
      try {
        const m = JSON.parse(strFromU8(entries[manifestPath])) as { kind?: string };
        if (m.kind === 'backend') return 'backend';
      } catch { /* fall through */ }
    }
  } catch { /* not a readable zip — let the installer surface the error */ }
  return 'frontend';
}

export type FrontendPluginHost = ReturnType<typeof useFrontendPlugins>;

export function useFrontendPlugins() {
  const [installed, setInstalled] = useState<InstalledPlugin[]>(() => loadJson<InstalledPlugin[]>(STORE_KEY, []));
  const [configs, setConfigs] = useState<Record<string, Record<string, unknown>>>(
    () => loadJson<Record<string, Record<string, unknown>>>(CONFIG_KEY, {}),
  );

  const installedRef = useRef(installed);
  installedRef.current = installed;
  // An agent added or removed one: take the project's list without a reload.
  useEffect(() => {
    const take = (event: Event) => {
      if ((event as CustomEvent<string[]>).detail.includes(STORE_KEY)) setInstalled(loadJson<InstalledPlugin[]>(STORE_KEY, []));
    };
    window.addEventListener(APP_STATE_LIVE_EVENT, take);
    return () => window.removeEventListener(APP_STATE_LIVE_EVENT, take);
  }, []);
  const [, setConsents] = useState(0);
  /** The person allows a package that came with a project or from an agent to run in this browser. */
  const allow = useCallback((plugin: InstalledPlugin): boolean => {
    const ok = trustPlugin(plugin);
    setConsents((n) => n + 1);
    return ok;
  }, []);
  const persistInstalled = (next: InstalledPlugin[]) => { setInstalled(next); saveJson(STORE_KEY, next); };

  const install = useCallback(async (file: File): Promise<{ ok: boolean; error?: string; id?: string }> => {
    try {
      const plugin = await parsePackage(file);
      const next = [...installedRef.current.filter((p) => p.id !== plugin.id), plugin];
      // Not persisted = not installed: say so instead of showing a plugin that
      // vanishes on the next reload.
      if (!saveJson(STORE_KEY, next)) {
        return { ok: false, error: 'Browser storage is full - the plugin could not be saved. Remove an unused plugin and try again.' };
      }
      trustPlugin(plugin); // the person chose this file here
      setInstalled(next);
      return { ok: true, id: plugin.id };
    } catch (err) {
      return { ok: false, error: err instanceof Error ? err.message : 'Install failed.' };
    }
  }, []);

  const uninstall = useCallback((id: string) => {
    persistInstalled(installed.filter((p) => p.id !== id));
  }, [installed]);

  const setConfigField = useCallback((id: string, key: string, value: unknown) => {
    const next = { ...configs, [id]: { ...(configs[id] ?? {}), [key]: value } };
    setConfigs(next);
    saveConfigs(next);
  }, [configs]);

  const setConfig = useCallback((id: string, value: Record<string, unknown>) => {
    const next = { ...configs, [id]: value };
    setConfigs(next);
    saveConfigs(next);
  }, [configs]);

  /** Replace every installed plugin's config in one shot (used by Import
   *  Project so the workbook's pluginConfigs sheet drives the state). The
   *  passed map fully replaces any existing config entries — anything
   *  absent from the map is wiped, matching the workbook-is-truth model. */
  const setAllConfigs = useCallback((next: Record<string, Record<string, unknown>>) => {
    setConfigs(next);
    saveConfigs(next);
  }, []);

  return {
    installed,
    isAllowed: isTrusted,
    allow,
    install,
    uninstall,
    getConfig: (id: string): Record<string, unknown> => configs[id] ?? {},
    /** Snapshot of every plugin's stored config — used by Export Project so
     *  the workbook can carry the user's plugin form values. */
    getAllConfigs: (): Record<string, Record<string, unknown>> => configs,
    setConfigField,
    setConfig,
    setAllConfigs,
  };
}
