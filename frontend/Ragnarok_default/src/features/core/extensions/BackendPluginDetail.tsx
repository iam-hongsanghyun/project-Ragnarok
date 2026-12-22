/**
 * Detail pane for one BACKEND (server-side) plugin.
 *
 * Renders the same config panel used for browser plugins (via PluginPanel), but
 * action hooks run on the server: a `transform`/`contribute` action POSTs to
 * `/api/plugins/{id}/{hook}`, the backend writes the model into the session, and
 * the parent rehydrates the editor from there. The model never enters the
 * browser — the frontend only sends config and reads back the session meta.
 *
 * A manifest `file` field is NOT rendered as a base64 input here (that put the
 * whole upload in the browser config — slow + leaky). Instead it becomes a
 * server-side file picker: the file is uploaded ONCE to the plugin's scratch
 * dir, and the config holds only the chosen filename. So nothing heavy lives in
 * the browser, and editing any other field stays cheap.
 */
import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  ModuleConfigField,
  ModuleConfigSchema,
  ModuleDescriptor,
  ModulePanelConfig,
  PluginAnalyticsEntry,
  WorkbookModel,
} from 'lib/types';
import {
  BackendPluginManifest,
  PluginFile,
  analyzeBackendPlugin,
  deletePluginFile,
  getPluginOptions,
  listPluginFiles,
  runBackendAction,
  runBackendHook,
  uploadPluginFile,
} from 'features/core/extensions/api';
import { fetchReportRuns } from 'features/studies/reporting/api';
import type { ReportRunOption } from 'features/studies/reporting/logic/types';
import type { SessionMeta } from 'features/core/session/api/session';
import type { PluginOptionsResolver } from 'features/core/extensions/logic/options';
import { PluginOptionsContext } from 'features/core/extensions/pluginOptionsContext';
import { useDebouncedValue } from 'shared/hooks/useDebouncedValue';
import { usePersistedState } from 'shared/hooks/usePersistedState';
import { inferPluginUi } from './PluginDetail';
import { PluginPanel } from './PluginPanel';
import { SearchableSelect } from 'shared/components/SearchableSelect';
import { useToast } from 'shared/components/Toast';

interface Props {
  manifest: BackendPluginManifest;
  model: WorkbookModel;
  /** The current run result — sent as `result` to `analyze(result, config)`. */
  results?: unknown;
  onBuilt: (meta: SessionMeta) => void;
}

/** Merge schema defaults under stored values so hooks see a complete config. */
function withDefaults(schema: ModuleConfigSchema | undefined, stored: Record<string, unknown>): Record<string, unknown> {
  if (!schema) return { ...stored };
  const out: Record<string, unknown> = {};
  for (const [key, field] of Object.entries(schema)) {
    if (field.type === 'group' || field.type === 'action') continue;
    if (field.default !== undefined) out[key] = field.default;
  }
  return { ...out, ...stored };
}

function toDescriptor(manifest: BackendPluginManifest, schema: ModuleConfigSchema): ModuleDescriptor {
  const m = manifest as unknown as Record<string, unknown>;
  return {
    id: manifest.id,
    name: manifest.name,
    version: manifest.version,
    sdkVersion: '',
    entry: '',
    entryPath: '',
    entryExists: true,
    description: manifest.description ?? '',
    capabilities: (manifest.capabilities ?? []) as ModuleDescriptor['capabilities'],
    permissions: [],
    compatible: true,
    valid: true,
    status: 'ready',
    diagnostics: [],
    manifestPath: 'manifest.json',
    modulePath: '(backend plugin)',
    isManaged: false,
    config: schema,
    panel: (m.panel ?? undefined) as ModulePanelConfig | undefined,
  };
}

/** Safety net: never persist an oversized/binary value (a stray base64 blob). */
function isHeavyValue(v: unknown): boolean {
  // An uploaded file value is not part of the project; the user must re-pick it after opening.
  return typeof v === 'string' && (v.length > 50_000 || v.startsWith('data:'));
}

/**
 * A backend plugin has NO external server — it fills its dropdowns through its
 * own `options(name, …)` hook, dispatched by Ragnarok (`/api/plugins/{id}/options`).
 * So we DEEP-walk the schema and rewrite every options/lookup spec declared as
 * ``source: 'server'`` (the frontend-plugin convention, POSTing to localhost:8765)
 * into ``source: 'plugin'``, carrying the old `endpoint` across as the option-set
 * `name`. This keeps backend plugins fully decoupled from any localhost server
 * even if their manifest still uses the older `server` spelling. The resolver
 * (provided via `PluginOptionsContext` below) then routes these through Ragnarok.
 */
function serverOptionsToPlugin(schema: ModuleConfigSchema): ModuleConfigSchema {
  const walk = (v: unknown): unknown => {
    if (Array.isArray(v)) return v.map(walk);
    if (v && typeof v === 'object') {
      const out: Record<string, unknown> = {};
      for (const [k, val] of Object.entries(v as Record<string, unknown>)) out[k] = walk(val);
      if (out.source === 'server') {
        out.source = 'plugin';
        if (out.name === undefined && typeof out.endpoint === 'string') out.name = out.endpoint;
        delete out.endpoint;
        delete out.baseUrlField;
      }
      return out;
    }
    return v;
  };
  return walk(schema) as ModuleConfigSchema;
}

/**
 * Upload-once + pick-from-dropdown control for a `file`-typed manifest field.
 * The file is streamed to the plugin's server-side scratch dir; the config
 * holds only the chosen filename.
 */
function ServerFilePicker({
  pluginId,
  fieldKey,
  field,
  value,
  onChange,
}: {
  pluginId: string;
  fieldKey: string;
  field: ModuleConfigField;
  value: string;
  onChange: (filename: string) => void;
}) {
  const { showToast } = useToast();
  const [files, setFiles] = useState<PluginFile[]>([]);
  const [busy, setBusy] = useState(false);
  const inputRef = useRef<HTMLInputElement | null>(null);

  const refresh = async () => {
    try { setFiles(await listPluginFiles(pluginId)); } catch { /* leave as-is */ }
  };
  useEffect(() => {
    void refresh();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pluginId]);

  const onUpload = async (file: File | undefined) => {
    if (!file) return;
    setBusy(true);
    try {
      const up = await uploadPluginFile(pluginId, file);
      await refresh();
      onChange(up.name);
      showToast(`Uploaded ${up.name}`, 'success');
    } catch (err) {
      showToast(`Upload failed: ${err instanceof Error ? err.message : 'error'}`, 'error');
    } finally {
      setBusy(false);
      if (inputRef.current) inputRef.current.value = '';
    }
  };

  const onDelete = async () => {
    if (!value) return;
    setBusy(true);
    try {
      await deletePluginFile(pluginId, value);
      onChange('');
      await refresh();
    } catch (err) {
      showToast(`Delete failed: ${err instanceof Error ? err.message : 'error'}`, 'error');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="sg-module-config-row sg-module-config-row--file">
      <span className="sg-module-config-label">{field.label ?? fieldKey}</span>
      <div className="be-file-picker">
        <SearchableSelect
          className="sg-module-config-select"
          value={value}
          options={[{ value: '', label: '— none —' }, ...files.map((f) => ({ value: f.name, label: f.name }))]}
          onChange={onChange}
          placeholder="Select an uploaded file…"
        />
        <input
          ref={inputRef}
          type="file"
          accept={field.accept}
          style={{ display: 'none' }}
          onChange={(e) => void onUpload(e.target.files?.[0])}
        />
        <button className="tb-btn" disabled={busy} onClick={() => inputRef.current?.click()}>
          {busy ? 'Uploading…' : 'Upload…'}
        </button>
        {value && (
          <button className="tb-btn tb-btn--muted" disabled={busy} onClick={() => void onDelete()} title="Delete this file from the server">
            Delete
          </button>
        )}
      </div>
      {field.description && <p className="sg-setting-hint">{field.description}</p>}
    </div>
  );
}

export function BackendPluginDetail({ manifest, model, results, onBuilt }: Props) {
  const { showToast } = useToast();
  // Config lives in plain React state (fast, in-memory) and is persisted to
  // localStorage on a DEBOUNCE — never on every keystroke. Heavy/binary values
  // are never persisted (and with the server-file picker the config no longer
  // holds file bytes at all — only a filename reference).
  const storeKey = `ui:be-plugin-cfg:${manifest.id}`;
  const [config, setConfig] = useState<Record<string, unknown>>(() => {
    try {
      const raw = window.localStorage.getItem(storeKey);
      return raw ? (JSON.parse(raw) as Record<string, unknown>) : {};
    } catch {
      return {};
    }
  });
  const setConfigValue = (key: string, value: unknown) => setConfig((prev) => ({ ...prev, [key]: value }));
  useEffect(() => {
    const id = window.setTimeout(() => {
      try {
        const slim: Record<string, unknown> = {};
        for (const [k, v] of Object.entries(config)) {
          if (!isHeavyValue(v)) slim[k] = v;
        }
        window.localStorage.setItem(storeKey, JSON.stringify(slim));
      } catch {
        /* quota / privacy mode — ignore */
      }
    }, 400);
    return () => window.clearTimeout(id);
  }, [config, storeKey]);
  const [busy, setBusy] = useState(false);

  // Contract v2 `multiRun`: the user picks stored runs; their names go to analyze
  // as `runs` and the server loads each run's analytics.
  const [selectedRuns, setSelectedRuns] = usePersistedState<string[]>(`ui:be-plugin-runs:${manifest.id}`, []);
  const [runOptions, setRunOptions] = useState<ReportRunOption[]>([]);
  useEffect(() => {
    if (!manifest.multiRun) return undefined;
    let cancelled = false;
    void fetchReportRuns()
      .then((list) => { if (!cancelled) setRunOptions(list); })
      .catch(() => { /* backend down — picker stays empty */ });
    return () => { cancelled = true; };
  }, [manifest.multiRun]);
  const runsKey = manifest.multiRun ? selectedRuns.join('\u0001') : '';
  const toggleRun = (name: string) =>
    setSelectedRuns(selectedRuns.includes(name) ? selectedRuns.filter((n) => n !== name) : [...selectedRuns, name]);

  // `file` fields are rendered as server-side pickers (above); everything else
  // is rendered by PluginPanel from a schema with the file fields removed.
  const fileFields = useMemo(
    () => Object.entries(manifest.config ?? {}).filter(([, f]) => f?.type === 'file'),
    [manifest.config],
  );
  const panelSchema = useMemo(() => {
    const out: ModuleConfigSchema = { ...(manifest.config ?? {}) };
    for (const [k] of fileFields) delete out[k];
    return serverOptionsToPlugin(out);
  }, [manifest.config, fileFields]);

  // Resolver for `optionsFrom: { source: 'plugin', name }` fields: POST the
  // current form config to this plugin's options() hook and return its rows. The
  // rows are filtered/labelled client-side by the existing optionsFromRows path.
  const resolveOptions = useMemo<PluginOptionsResolver>(
    () => (name, cfg) => getPluginOptions(manifest.id, name, withDefaults(manifest.config, cfg)),
    [manifest.id, manifest.config],
  );

  const descriptor = useMemo(() => toDescriptor(manifest, panelSchema), [manifest, panelSchema]);
  const carriers = useMemo(
    () => ((model.carriers as Array<Record<string, unknown>> | undefined) ?? []).map((r) => String(r.name ?? '')).filter(Boolean),
    [model.carriers],
  );

  // Auto-run the analyze hook server-side so the Output tab shows the plugin's
  // analytics (e.g. the importer's capacity-by-year), mirroring how frontend
  // plugins populate it. Re-runs when the config changes — debounced so typing
  // never fires per keystroke; the result is null when the plugin has no
  // analyze hook or it fails (Output then shows the empty hint).
  //
  // EXCEPTION: plugins that declare `analyzeOnDemand` (their analyze is
  // expensive — e.g. the region analyzer reads a full year of dispatch) are NOT
  // auto-run, so opening the panel stays instant. The user triggers them with
  // the "Run analysis" button below.
  const [analytics, setAnalytics] = useState<PluginAnalyticsEntry | null>(null);
  const [analyzing, setAnalyzing] = useState(false);
  const configKey = useDebouncedValue(JSON.stringify(withDefaults(manifest.config, config)), 500);
  useEffect(() => {
    if (!manifest.hooks.analyze) {
      setAnalytics(null);
      return undefined;
    }
    if (manifest.analyzeOnDemand) {
      // Don't auto-run; reset so a stale result from a previous plugin/config
      // doesn't linger. The button drives the (re-)run.
      setAnalytics(null);
      return undefined;
    }
    let cancelled = false;
    (async () => {
      try {
        const data = await analyzeBackendPlugin(
          manifest.id, results ?? {}, JSON.parse(configKey) as Record<string, unknown>, runsKey ? runsKey.split('\u0001') : [],
        );
        if (!cancelled) setAnalytics({ name: manifest.name, ui: inferPluginUi(data), data });
      } catch {
        if (!cancelled) setAnalytics(null);
      }
    })();
    return () => { cancelled = true; };
  }, [manifest.id, manifest.name, manifest.hooks.analyze, manifest.analyzeOnDemand, configKey, results, runsKey]);

  // Manual trigger for on-demand analyze plugins (uses the current config).
  const runAnalysis = async () => {
    if (!manifest.hooks.analyze) return;
    setAnalyzing(true);
    try {
      const data = await analyzeBackendPlugin(
        manifest.id, results ?? {}, withDefaults(manifest.config, config) as Record<string, unknown>,
        manifest.multiRun ? selectedRuns : [],
      );
      setAnalytics({ name: manifest.name, ui: inferPluginUi(data), data });
    } catch (err) {
      setAnalytics(null);
      showToast(`${manifest.name}: ${err instanceof Error ? err.message : 'analysis failed'}`, 'error');
    } finally {
      setAnalyzing(false);
    }
  };

  const runHook = async (hook: 'transform' | 'contribute', successMessage?: string) => {
    setBusy(true);
    try {
      // The topbar/session name is derived downstream by `resetForNewModel` from
      // the built model's scenario (always `{scenario||untitled}_{ISO-T}.xlsx`), so
      // this is just the backend session-meta record — keep it the plugin id.
      const meta = await runBackendHook(manifest.id, hook, withDefaults(manifest.config, config), {
        filename: `${manifest.id}.xlsx`,
      });
      onBuilt(meta);
      showToast(successMessage ?? `${manifest.name}: applied to the session.`, 'success');
    } catch (err) {
      showToast(`${manifest.name}: ${err instanceof Error ? err.message : 'failed'}`, 'error');
    } finally {
      setBusy(false);
    }
  };

  // In-form action button. `transform`/`contribute` run the build path; any
  // other hook name invokes the same-named function exported by the plugin's
  // plugin.py via POST /action (mirroring the frontend-plugin contract). A
  // returned `config` patch is written back into the form — e.g. the importer's
  // "Fill table from carriers" button populating the replacements table.
  const handleAction = async (_moduleId: string, _fieldKey: string, field: ModuleConfigField) => {
    const hook = field.hook ?? (manifest.hooks.transform ? 'transform' : 'contribute');
    if (hook === 'transform' || hook === 'contribute') {
      await runHook(hook, field.successMessage);
      return;
    }
    try {
      const res = await runBackendAction(manifest.id, hook, withDefaults(manifest.config, config));
      if (res.ok && res.config && typeof res.config === 'object') {
        for (const [key, value] of Object.entries(res.config)) {
          setConfigValue(key, value);
        }
      }
      showToast(res.message || field.successMessage || `${manifest.name}: ${hook} done.`, res.ok ? 'success' : 'error');
    } catch (err) {
      showToast(`${manifest.name}: ${err instanceof Error ? err.message : 'failed'}`, 'error');
    }
  };

  const hasActionField = Object.values(manifest.config ?? {}).some((f) => f?.type === 'action');
  const fallbackHook: 'transform' | 'contribute' | null =
    manifest.hooks.transform ? 'transform' : manifest.hooks.contribute ? 'contribute' : null;

  return (
    <div className="plugin-detail">
      {fileFields.length > 0 && (
        <div className="plugin-panel-section be-file-section">
          {fileFields.map(([key, field]) => (
            <ServerFilePicker
              key={key}
              pluginId={manifest.id}
              fieldKey={key}
              field={field}
              value={String(config[key] ?? '')}
              onChange={(filename) => setConfigValue(key, filename)}
            />
          ))}
        </div>
      )}
      {manifest.multiRun && manifest.hooks.analyze && (
        <div className="plugin-panel-section be-run-picker">
          <span className="sg-module-config-label">Stored runs to analyse</span>
          {runOptions.length === 0 ? (
            <p className="sg-setting-hint">No stored runs yet — solve a model first.</p>
          ) : (
            <ul className="be-run-picker-list">
              {runOptions.map((r) => (
                <li key={r.name}>
                  <label>
                    <input
                      type="checkbox"
                      checked={selectedRuns.includes(r.name)}
                      onChange={() => toggleRun(r.name)}
                    />{' '}
                    {r.label || r.name}
                  </label>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
      <PluginOptionsContext.Provider value={resolveOptions}>
        <PluginPanel
          modules={[descriptor]}
          moduleConfigs={{ [manifest.id]: withDefaults(panelSchema, config) }}
          onModuleConfigChange={(_id, key, value) => setConfigValue(key, value)}
          carriers={carriers}
          model={model}
          pluginAnalytics={analytics ? { [manifest.id]: analytics } : {}}
          onModuleAction={handleAction}
        />
      </PluginOptionsContext.Provider>
      {manifest.analyzeOnDemand && manifest.hooks.analyze && (
        <div className="sg-setting-row plugin-detail-footer">
          <button className="tb-btn tb-btn--primary" disabled={analyzing} onClick={runAnalysis}>
            {analyzing ? 'Analyzing…' : analytics ? 'Re-run analysis' : 'Run analysis'}
          </button>
        </div>
      )}
      {fallbackHook && !hasActionField && (
        <div className="sg-setting-row plugin-detail-footer">
          <button className="tb-btn" disabled={busy} onClick={() => runHook(fallbackHook)}>
            {busy ? 'Working…' : 'Build & load into Ragnarok'}
          </button>
        </div>
      )}
    </div>
  );
}
