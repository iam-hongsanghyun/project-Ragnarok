/**
 * ChainView — the Chain tab: the plans a rolling run follows (yearly limits, storage levels) and the settings that decide
 * how closely it follows them.
 *
 * Plans are rows of the workbook sheet `RAGNAROK_ChainPaths`, edited through the backend so that the screen and the MCP
 * tools share one check. Settings are a project setting (`CHAIN_SETTINGS_KEY` in localStorage, saved in `_app_state`);
 * their labels, units, bounds and measured effects come from the backend.
 */
import React from 'react';
import { usePersistedState } from '../../shared/hooks/usePersistedState';
import { ViewPaneHeader, ViewPanel } from '../../shared/components/primitives';
import {
  CHAIN_SETTINGS_KEY, deleteChainPath, getChainPaths, pointsToText, setChainPath, textToPoints,
  type ChainPath, type ChainPathsInfo, type ChainSetting, type ChainSettings, type PathEdit, type PathKind, type SettingValue,
} from 'lib/api/chain';
import './chain.css';

const KIND_LABELS: Record<PathKind, string> = { yearly_limits: 'Yearly limit', storage_level: 'Storage level' };
const VALUE_HINT: Record<PathKind, string> = {
  yearly_limits: 'value = used since the start of the limit period (MWh or tCO2)',
  storage_level: 'value = stored energy (MWh)',
};

export interface ChainViewProps {
  /** The browser's workbook; the plans are read again when it changes. */
  model: object;
  hasModel: boolean;
  /** Push the browser's workbook to the session (the server reads the session). */
  onSessionSync: () => Promise<void>;
  /** Pull the session's sheets back after the server wrote them. */
  onSessionRefresh: () => Promise<void>;
}

/** Why `text` is not a valid value of `s`, or null. */
export function settingProblem(s: Pick<ChainSetting, 'min' | 'below'>, text: string): string | null {
  const n = Number(text);
  if (!text.trim() || !Number.isFinite(n)) return 'Enter a number.';
  if (s.min !== null && n < s.min) return `Must be at least ${s.min}.`;
  if (s.below !== null && n >= s.below) return `Must be below ${s.below}.`;
  return null;
}

function NumberField({ label, value, bounds, placeholder, onCommit }: {
  label: string;
  value: SettingValue | null;
  bounds: Pick<ChainSetting, 'min' | 'below'>;
  placeholder?: string;
  /** null = cleared (only when there is a placeholder to fall back to). */
  onCommit: (value: number | null) => void;
}) {
  const shown = value === null ? '' : String(value);
  const [text, setText] = React.useState(shown);
  React.useEffect(() => setText(shown), [shown]);
  const cleared = !text.trim() && placeholder !== undefined;
  const problem = cleared ? null : settingProblem(bounds, text);
  const commit = () => {
    if (text === shown) return;
    if (problem) setText(shown);
    else onCommit(cleared ? null : Number(text));
  };
  return (
    <span className="chain-number">
      <input type="text" inputMode="decimal" aria-label={label} aria-invalid={!!problem} value={text} placeholder={placeholder}
        onChange={(e) => setText(e.target.value)} onBlur={commit}
        onKeyDown={(e) => { if (e.key === 'Enter') commit(); if (e.key === 'Escape') setText(shown); }} />
      {problem && text !== shown && <span className="chain-problem">{problem}</span>}
    </span>
  );
}

function SettingsTable({ specs, stated, onChange }: {
  specs: ChainSetting[];
  stated: ChainSettings;
  onChange: (key: string, value: SettingValue | null) => void;
}) {
  return (
    <table className="chain-table">
      <thead><tr><th>Setting</th><th>Value</th><th>Unit</th><th>What it does</th></tr></thead>
      <tbody>
        {specs.map((s) => {
          const isSet = s.key in stated;
          const value = isSet ? stated[s.key] : s.startingValue;
          return (
            <tr key={s.key}>
              <td>{s.label}</td>
              <td>
                {s.choices.length
                  ? (
                    <select aria-label={s.label} value={String(value)} onChange={(e) => onChange(s.key, e.target.value)}>
                      {s.choices.map((c) => <option key={c} value={c}>{c}</option>)}
                    </select>
                  )
                  : <NumberField label={s.label} value={value} bounds={s} onCommit={(v) => onChange(s.key, v)} />}
                {isSet
                  ? <button type="button" className="chain-link" onClick={() => onChange(s.key, null)}>Back to {String(s.startingValue)}</button>
                  : <span className="chain-muted"> starting value</span>}
              </td>
              <td className="chain-muted">{s.unit}</td>
              <td>{s.meaning}{s.effect && <p className="chain-effect">{s.effect}</p>}</td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

function PathEditor({ path, info, busy, onSave, onCancel }: {
  /** null = a new plan. */
  path: ChainPath | null;
  info: ChainPathsInfo;
  busy: boolean;
  onSave: (edit: PathEdit) => void;
  onCancel: () => void;
}) {
  const [kind, setKind] = React.useState<PathKind>(path?.kind ?? 'yearly_limits');
  const [name, setName] = React.useState(path?.name ?? '');
  const [text, setText] = React.useState(() => pointsToText(path?.rows ?? []));
  const [error, setError] = React.useState<string | null>(null);
  const targets = info.canFollow[kind];
  const target = targets.find((t) => t.name === name);

  const save = () => {
    try {
      const rows = textToPoints(text);
      if (!rows.length) throw new Error('Write at least one line.');
      setError(null);
      onSave({ kind, name: name.trim(), rows, ...(path ? {} : { unit: target?.unit }) });
    } catch (e) {
      setError((e as Error).message);
    }
  };

  return (
    <div className="chain-editor">
      {!path && (
        <div className="chain-row">
          <label className="chain-field">
            <span>What it plans</span>
            <select value={kind} onChange={(e) => { setKind(e.target.value as PathKind); setName(''); }}>
              {(Object.keys(KIND_LABELS) as PathKind[]).map((k) => <option key={k} value={k}>{KIND_LABELS[k]}</option>)}
            </select>
          </label>
          <label className="chain-field">
            <span>Name</span>
            <input value={name} list="chain-targets" aria-label="Name of the limit or storage" onChange={(e) => setName(e.target.value)} />
            <datalist id="chain-targets">{targets.map((t) => <option key={t.name} value={t.name} />)}</datalist>
          </label>
          {target?.total !== undefined && target.total !== null && <span className="chain-muted">Total {target.total} {target.unit}</span>}
          {!targets.length && <span className="chain-muted">The workbook has no {KIND_LABELS[kind].toLowerCase()} to plan.</span>}
        </div>
      )}
      <label className="chain-field">
        <span>One line per point: time, value, price. {VALUE_HINT[kind]}, linear in between; price in currency per unit. Paste from a spreadsheet works.</span>
        <textarea value={text} rows={8} spellCheck={false} aria-label="Points of the plan" placeholder={'2030-01-01 00:00\t0\t25\n2030-12-31 23:00\t1000000\t25'}
          onChange={(e) => setText(e.target.value)} />
      </label>
      {error && <p className="chain-error" role="alert">{error}</p>}
      <div className="chain-row">
        <button type="button" className="primary-button sm" disabled={busy || !name.trim()} onClick={save}>Save plan</button>
        <button type="button" className="ghost-button sm" onClick={onCancel}>Cancel</button>
      </div>
    </div>
  );
}

const priceText = (p: ChainPath) => (p.minPrice === p.maxPrice ? String(p.minPrice) : `${p.minPrice} to ${p.maxPrice}`);

export function ChainView({ model, hasModel, onSessionSync, onSessionRefresh }: ChainViewProps) {
  const [saved, setSaved] = usePersistedState<ChainSettings>(CHAIN_SETTINGS_KEY, {});
  const stated = saved && typeof saved === 'object' ? saved : {};
  const [info, setInfo] = React.useState<ChainPathsInfo | null>(null);
  const [error, setError] = React.useState<string | null>(null);
  const [warning, setWarning] = React.useState<string | null>(null);
  const [busy, setBusy] = React.useState(false);
  const [editing, setEditing] = React.useState<ChainPath | 'new' | null>(null);

  const syncRef = React.useRef(onSessionSync);
  syncRef.current = onSessionSync;

  /** Run one server action; errors land on the screen. */
  const run = React.useCallback(async (action: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    try { await action(); } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }, []);

  React.useEffect(() => {
    if (!hasModel) { setInfo(null); return undefined; }
    let live = true;
    void run(async () => {
      await syncRef.current();
      const next = await getChainPaths();
      if (live) setInfo(next);
    });
    return () => { live = false; };
  }, [model, hasModel, run]);

  const change = (action: () => Promise<{ warning?: string | null }>) => run(async () => {
    await onSessionSync();
    const result = await action();
    setWarning(result.warning ?? null);
    await onSessionRefresh();
    setInfo(await getChainPaths());
    setEditing(null);
  });
  const write = (edit: PathEdit) => void change(() => setChainPath(edit));
  const openEditor = (p: ChainPath) => void run(async () => {
    const full = await getChainPaths({ kind: p.kind, name: p.name });
    setEditing(full.paths[0] ?? null);
  });
  const setSetting = (key: string, value: SettingValue | null) => {
    const { [key]: _old, ...rest } = stated;
    setSaved(value === null ? rest : { ...rest, [key]: value });
  };

  const setting = (key: string) => {
    const s = info?.settings.find((x) => x.key === key);
    return stated[key] ?? s?.startingValue ?? '';
  };
  const bandSpec = info?.settings.find((s) => s.key === 'band') ?? { min: 0, below: 1 };

  return (
    <ViewPanel name="chain">
      <ViewPaneHeader variant="analytics">
        <div className="chain-header">
          <strong>Chain</strong>
          <span className="chain-muted">{info ? `${info.paths.length} plan${info.paths.length === 1 ? '' : 's'}` : ''}</span>
        </div>
      </ViewPaneHeader>
      <div className="chain-scroll">
        <p className="chain-note">
          A rolling run solves one window at a time and cannot see the rest of the year. A plan tells it how much of a yearly
          limit may be used by each date, or what level a storage should hold. Plans are rows of the sheet{' '}
          <code>RAGNAROK_ChainPaths</code>; the settings are saved in the project.
        </p>
        {!hasModel && <p className="chain-note">Load or build a model first.</p>}
        {error && <p className="chain-error" role="alert">{error}</p>}
        {warning && <p className="chain-warning" role="status">{warning}</p>}
        {info?.problem && <p className="chain-error" role="alert">The plans cannot be read, and a run would stop: {info.problem}</p>}
        {info && info.paths.length > 0 && !info.rolling && (
          <p className="chain-warning" role="status">Rolling horizon is off in the saved run settings. Plans act only in a rolling run.</p>
        )}

        {info && (
          <>
            <section className="chain-section">
              <div className="chain-row">
                <h4>Plans</h4>
                <button type="button" className="primary-button sm" disabled={busy || !!editing} onClick={() => setEditing('new')}>Add plan</button>
              </div>
              {editing === 'new' && <PathEditor path={null} info={info} busy={busy} onSave={write} onCancel={() => setEditing(null)} />}
              {info.paths.length > 0 ? (
                <table className="chain-table">
                  <thead><tr><th>Plan</th><th>Method</th><th>Band</th><th>Price</th><th>Points</th><th>Last value</th><th /></tr></thead>
                  <tbody>
                    {info.paths.map((p) => {
                      const method = p.ownMethod ?? String(setting('method'));
                      return (
                        <React.Fragment key={`${p.kind}/${p.name}`}>
                          <tr>
                            <td><strong>{p.name}</strong><br /><span className="chain-muted">{KIND_LABELS[p.kind]}</span></td>
                            <td>
                              <select aria-label={`Method of ${p.name}`} value={p.ownMethod ?? 'default'} disabled={busy}
                                onChange={(e) => write({ kind: p.kind, name: p.name, method: e.target.value })}>
                                <option value="default">As the setting ({String(setting('method'))})</option>
                                {info.methods.map((m) => <option key={m} value={m}>{m}</option>)}
                              </select>
                            </td>
                            <td>
                              {method === 'target'
                                ? (
                                  <NumberField label={`Band of ${p.name}`} value={p.ownBand} bounds={bandSpec} placeholder={`${setting('band')} (setting)`}
                                    onCommit={(v) => write({ kind: p.kind, name: p.name, band: v ?? 'default' })} />
                                )
                                : <span className="chain-muted">not used</span>}
                            </td>
                            <td>{priceText(p)}</td>
                            <td title={`${p.firstTime} to ${p.lastTime}`}>{p.points}</td>
                            <td>{p.lastValue} {p.unit}</td>
                            <td className="chain-row-actions">
                              <button type="button" className="ghost-button sm" disabled={busy || !!editing} onClick={() => openEditor(p)}>Edit points</button>
                              <button type="button" className="ghost-button sm" disabled={busy} onClick={() => void change(() => deleteChainPath(p.kind, p.name).then(() => ({})))}>Delete</button>
                            </td>
                          </tr>
                          {editing && editing !== 'new' && editing.kind === p.kind && editing.name === p.name && (
                            <tr><td colSpan={7}><PathEditor path={editing} info={info} busy={busy} onSave={write} onCancel={() => setEditing(null)} /></td></tr>
                          )}
                        </React.Fragment>
                      );
                    })}
                  </tbody>
                </table>
              ) : (!editing && <p className="chain-note">No plans. Without one, each window gets a share of a yearly limit by its hours.</p>)}
            </section>

            <section className="chain-section">
              <h4>Settings</h4>
              <SettingsTable specs={info.settings} stated={stated} onChange={setSetting} />
            </section>
          </>
        )}
      </div>
    </ViewPanel>
  );
}
