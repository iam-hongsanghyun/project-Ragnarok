/**
 * MarketSimView: the market simulation, under the switch of the Chain tab or, without that module, in a tab of its own. Settings and check of the inputs, the stored runs, and the run that is open with its cards
 * (`cards.ts`). Settings are a project setting (`MARKET_SETTINGS_KEY`); a run works in its own process on the server.
 */
import React from 'react';
import { usePersistedState } from 'shared/hooks/usePersistedState';
import { useServerChange } from 'shared/hooks/useServerChange';
import { ViewPaneHeader, ViewPanel } from 'shared/components/primitives';
import {
  checkInputs, continueRun, deleteRun, getConnected, getRun, isActive, listRuns, MARKET_SETTINGS_KEY, STAGES, startRun, stopRun,
  type Connected, type InputCheck, type MarketRun, type MarketRunDetail, type MarketSettings, type RunStatus, type Stage,
} from './api';
import { MARKET_CARDS } from './cards';
import type { OnEdit } from '../market_rules/ruleEdits';
import { SettingsForm } from './Settings';
import './market-sim.css';

const STATUS: Record<RunStatus, string> = {
  new: 'Starting', starting: 'Starting', running: 'Running', stopping: 'Stopping after this step', stopped: 'Stopped', interrupted: 'Interrupted', failed: 'Failed', done: 'Done',
};
const PART: Record<string, string> = { dispatch: 'Dispatch and prices', ledger: 'Ledger', finance: 'Project finance', pasa: 'PASA' };

/** The steps that are no stage. */
const STEP: Record<string, string> = { OPEN: 'Begin of', END: 'End of' };

export interface MarketSimViewProps {
  /** The switch between optimisation and simulation, when this is shown in the Chain tab. */
  modeSwitch?: React.ReactNode;
  /** The browser's workbook: names of policies, and a check that no longer fits is dropped when it changes. */
  model: Record<string, unknown>;
  /** Edit a sheet of the workbook: undoable, and sent to the session. */
  onEdit: OnEdit;
  /** How often a run at work is asked how far it is (s). */
  pollSeconds: number;
}

export function MarketSimView({ modeSwitch, model, onEdit, pollSeconds }: MarketSimViewProps) {
  const [settings, setSettings] = usePersistedState<MarketSettings>(MARKET_SETTINGS_KEY, {});
  const [open, setOpen] = usePersistedState<string | null>('ui:market:run', null);
  const [connected, setConnected] = React.useState<Connected | null>(null);
  const [checked, setChecked] = React.useState<InputCheck | null>(null);
  const [runs, setRuns] = React.useState<MarketRun[]>([]);
  const [detail, setDetail] = React.useState<MarketRunDetail | null>(null);
  const [title, setTitle] = React.useState('');
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);
  const [readError, setReadError] = React.useState<string | null>(null);
  const shown = React.useRef(open);
  shown.current = open;
  // An edit that is still on its way: a check or a run reads the session, so it waits for it.
  const saving = React.useRef<Promise<unknown>>(Promise.resolve());
  const edit: OnEdit = (sheet, ops) => { const sent = onEdit(sheet, ops); saving.current = Promise.all([saving.current, sent]); return sent; };

  const policies = React.useMemo(() => {
    const rows = Array.isArray(model.RAGNAROK_SimPolicies) ? (model.RAGNAROK_SimPolicies as Record<string, unknown>[]) : [];
    return Array.from(new Set(rows.map((r) => String(r.policy ?? '')).filter(Boolean)));
  }, [model]);

  const refresh = React.useCallback(async () => {
    try {
      const all = await listRuns();
      setRuns(all);
      const name = shown.current;
      const found = name && all.some((r) => r.run === name) ? await getRun(name) : null;
      if (shown.current === name) setDetail(found);
      setReadError(null);
    } catch (e) {
      setReadError((e as Error).message);
    }
  }, []);

  React.useEffect(() => { getConnected().then(setConnected).catch(() => setConnected(null)); }, []);
  React.useEffect(() => { void refresh(); }, [refresh, open]);
  React.useEffect(() => { setChecked(null); }, [settings, model]);
  useServerChange(['market'], () => { void refresh(); });
  const working = runs.some((r) => isActive(r.status));
  React.useEffect(() => {
    if (!working) return undefined;
    const timer = setInterval(() => { void refresh(); }, pollSeconds * 1000);
    return () => clearInterval(timer);
  }, [working, pollSeconds, refresh]);

  const act = async (work: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    try { await work(); } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  };
  const check = () => act(async () => { await saving.current; const found = await checkInputs(settings); setChecked(found); setConnected(found.connected); });
  const start = () => act(async () => { await saving.current; const made = await startRun(title.trim(), settings); setOpen(made.run); setTitle(''); await refresh(); });
  const onRun = (work: (run: string) => Promise<unknown>) => (run: string) => act(async () => { await work(run); await refresh(); });
  const remove = (r: MarketRun) => {
    if (window.confirm(`Delete ${r.title || r.run} for good?`)) void onRun(deleteRun)(r.run);
  };

  return (
    <ViewPanel name="market-sim">
      <ViewPaneHeader><div className="msim-header"><strong>{modeSwitch ? 'Chain' : 'Actor market'}</strong>{modeSwitch}<span className="msim-note">Companies decide by year, month and day.</span></div></ViewPaneHeader>
      <div className="msim-scroll">
        <section className="msim-section">
          <h4>Settings</h4>
          <SettingsForm settings={settings} onChange={setSettings} policies={policies} connected={connected} />
          {connected && (
            <p className="msim-note">
              {Object.entries(PART).map(([key, label]) => `${label}: ${connected[key] ? 'connected' : 'not connected'}`).join('. ')}.
            </p>
          )}
          <div className="msim-row">
            <button type="button" className="ghost-button sm" disabled={busy} onClick={() => void check()}>Check inputs</button>
            <label className="msim-field"><span>Title</span><input aria-label="Title of the run" value={title} onChange={(e) => setTitle(e.target.value)} /></label>
            <button type="button" className="primary-button sm" disabled={busy} onClick={() => void start()}>Run</button>
          </div>
          {error && <p className="msim-error" role="alert">{error}</p>}
          {checked && <CheckResult checked={checked} />}
        </section>

        {MARKET_CARDS.map((c) => c.place === 'inputs' && <section key={c.id} className="msim-section"><h4>{c.title}</h4><c.Card runs={runs} pollSeconds={pollSeconds} model={model} onEdit={edit} /></section>)}

        <section className="msim-section">
          <h4>Runs</h4>
          {readError && <p className="msim-error" role="alert">{readError}</p>}
          {runs.length === 0 && !readError && <p className="msim-note">No runs yet.</p>}
          {runs.length > 0 && (
            <table className="msim-table">
              <thead><tr><th>Run</th><th>Started</th><th>Stages</th><th>Status</th><th>Steps</th><th /></tr></thead>
              <tbody>
                {runs.map((r) => (
                  <tr key={r.run} className={r.run === open ? 'is-open' : undefined}>
                    <td><button type="button" className="msim-link" onClick={() => setOpen(r.run)}>{r.title || r.run}</button></td>
                    <td>{r.created.slice(0, 16).replace('T', ' ')}</td>
                    <td>{r.stages.join(', ')}</td>
                    <td>{STATUS[r.status]}</td>
                    <td><progress value={r.done} max={r.steps} aria-label={`Steps of ${r.title || r.run}`} /> {r.done} of {r.steps}{r.last ? `, ${r.last.start.slice(0, 10)}` : ''}</td>
                    <td className="msim-actions">
                      {isActive(r.status)
                        ? <button type="button" className="ghost-button sm" disabled={busy || r.status === 'stopping'} onClick={() => void onRun(stopRun)(r.run)}>Stop</button>
                        : <>
                          {r.status !== 'done' && <button type="button" className="ghost-button sm" disabled={busy} onClick={() => void onRun(continueRun)(r.run)}>Continue</button>}
                          <button type="button" className="ghost-button sm" disabled={busy} onClick={() => remove(r)}>Delete</button>
                        </>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>

        {detail && detail.run === open && (
          <>
            <Remarks detail={detail} />
            {detail.stages.length < STAGES.length && (
              <p className="msim-note">{STAGES.filter((s) => !detail.stages.includes(s)).join(', ')} did not run, so there is no result of {detail.stages.length === STAGES.length - 1 ? 'it' : 'them'}.</p>
            )}
            {MARKET_CARDS.map((c) => c.place === 'run' && c.stages.some((s) => detail.stages.includes(s)) && (
              <section key={c.id} className="msim-section" aria-label={c.title}>
                <h4>{c.stages.filter((s) => detail.stages.includes(s)).join(', ')} | {c.title}: {detail.title || detail.run}</h4>
                <c.Card run={detail.run} done={detail.done} detail={detail} />
              </section>
            ))}
          </>
        )}
      </div>
    </ViewPanel>
  );
}

const UNIT: Record<Stage, string> = { LT: 'year(s)', PASA: 'year(s)', MT: 'month(s)', ST: 'day(s)' };

function CheckResult({ checked }: { checked: InputCheck }) {
  const { steps, tables } = checked;
  return (
    <div role="status">
      {checked.ok
        ? <p className="msim-note">The inputs are complete.</p>
        : <><p className="msim-error">{checked.problems.length} problem(s) stop a run:</p><ul className="msim-list">{checked.problems.map((p) => <li key={p}>{p}</li>)}</ul></>}
      {checked.notes.length > 0 && <ul className="msim-list msim-note">{checked.notes.map((n) => <li key={n}>{n}</li>)}</ul>}
      {steps && <p className="msim-note">{STAGES.filter((s) => steps[s]).map((s) => `${s}: ${steps[s]} ${UNIT[s]}`).join(', ')}.</p>}
      {Object.keys(tables).length > 0 && <p className="msim-note">{Object.entries(tables).map(([name, rows]) => `${name} ${rows}`).join(', ')} rows.</p>}
    </div>
  );
}

/** The error of a run, and each different remark once with the steps it was made in. */
function Remarks({ detail }: { detail: MarketRunDetail }) {
  const remarks = React.useMemo(() => {
    const found = new Map<string, string[]>();
    for (const s of detail.log) for (const n of s.notes) found.set(n, [...(found.get(n) ?? []), `${STEP[s.stage] ?? s.stage} ${STEP[s.stage] ? s.year : s.start.slice(0, 10)}`]);
    return Array.from(found);
  }, [detail.log]);
  if (!detail.error && remarks.length === 0) return null;
  return (
    <section className="msim-section" aria-label="Remarks">
      <h4>Remarks: {detail.title || detail.run}</h4>
      {detail.error && <p className="msim-error" role="alert">{detail.error}</p>}
      <ul className="msim-list msim-note">
        {remarks.map(([note, where]) => <li key={note}>{note} ({where[0]}{where.length > 1 ? ` and ${where.length - 1} more step(s)` : ''})</li>)}
      </ul>
    </section>
  );
}
