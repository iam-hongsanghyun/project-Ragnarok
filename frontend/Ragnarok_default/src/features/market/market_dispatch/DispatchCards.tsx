/**
 * Two cards of the market screen. `TryDayCard`: solve one day of the model as it is, before any run. `RunDispatchCard`: the
 * days of a stored run. The screen of the market simulation lists them (`market_clock/cards.ts`).
 */
import React from 'react';
import { usePersistedState } from 'shared/hooks/usePersistedState';
import { DayResult } from './DayResult';
import { dayOfRun, tryDay, type DayCost, type DayTables, type TriedDay } from './api';

const money = (v: number) => (Math.round(v) || 0).toLocaleString('en-US');
const text = (e: unknown) => (e instanceof Error ? e.message : String(e));
const PARTS: [keyof DayCost, string][] = [['energy', 'Energy'], ['commitment', 'Start and no-load'], ['shortage', 'Lost load'], ['rules', 'Rules not kept'], ['total', 'Total']];

const Problem = ({ children }: { children: string }) => <p className="sg-setting-hint" role="alert" style={{ color: 'var(--danger, #dc2626)' }}>{children}</p>;

export function TryDayCard() {
  const [cfg, setCfg] = usePersistedState<{ day: string; policy: string }>('ui:market:dispatch-day', { day: '', policy: '' });
  const [result, setResult] = React.useState<TriedDay | null>(null);
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);

  const work = async () => {
    setBusy(true);
    setError(null);
    try {
      setResult(await tryDay(cfg.day, cfg.policy.trim()));
    } catch (e) {
      setError(text(e));
      setResult(null);
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <div className="sg-setting-row">
        <label className="sg-setting-label">
          Day
          <input type="date" className="sg-text-input" value={cfg.day} onChange={(e) => setCfg({ ...cfg, day: e.target.value })} />
        </label>
        <label className="sg-setting-label">
          Policy
          <input type="text" className="sg-text-input" placeholder="none" value={cfg.policy} onChange={(e) => setCfg({ ...cfg, policy: e.target.value })} />
        </label>
        <button type="button" className="tb-btn tb-btn--active" disabled={busy || !cfg.day} onClick={() => void work()}>{busy ? 'Solving...' : 'Solve this day'}</button>
      </div>
      {error && <Problem>{error}</Problem>}
      {result && (
        <>
          <div className="econ-table-wrap">
            <table className="econ-table">
              <thead><tr><th>Cost of the day</th>{PARTS.map(([k, label]) => <th key={k} className="num">{label}</th>)}</tr></thead>
              <tbody>
                {(['market', 'actual'] as const).filter((k) => k === 'actual' || result.price_rule === 'uniform').map((k) => (
                  <tr key={k}><td>{k === 'market' ? 'Market schedule' : 'Actual dispatch'}</td>{PARTS.map(([part]) => <td key={part} className="num">{money(result.costs[k][part])}</td>)}</tr>
                ))}
              </tbody>
            </table>
          </div>
          {result.rule_cost != null && <p className="econ-note">The must-run rules add {money(result.rule_cost)} to the actual day.</p>}
          <DayResult tables={result.tables} />
          {result.notes.map((n) => <p key={n} className="econ-note">{n}</p>)}
        </>
      )}
    </>
  );
}

export interface RunDispatchProps {
  run: string;
  /** Steps done; a run at work adds days. */
  done: number;
  detail: { log: { stage: string; start: string; end: string }[] };
}

export function RunDispatchCard({ run, detail }: RunDispatchProps) {
  const days = React.useMemo(() => detail.log.filter((s) => s.stage === 'ST'), [detail.log]);
  const [chosen, setChosen] = React.useState('');
  const [tables, setTables] = React.useState<DayTables | null>(null);
  const [error, setError] = React.useState<string | null>(null);
  const { start, end } = days.find((d) => d.start === chosen) ?? days[0] ?? { start: '', end: '' };

  React.useEffect(() => {
    if (!start) { setTables(null); return undefined; }
    let live = true;
    dayOfRun(run, start, end)
      .then((t) => { if (live) { setTables(t); setError(null); } })
      .catch((e) => { if (live) { setTables(null); setError(text(e)); } });
    return () => { live = false; };
  }, [run, start, end]);

  if (days.length === 0) return <p className="econ-note">No day is simulated yet.</p>;
  return (
    <>
      <div className="sg-setting-row">
        <label className="sg-setting-label">
          Day
          <select className="sg-text-input" value={start} onChange={(e) => setChosen(e.target.value)}>
            {days.map((d) => <option key={d.start} value={d.start}>{d.start.slice(0, 10)}{d.end.slice(0, 10) === d.start.slice(0, 10) ? '' : ` to ${d.end.slice(0, 10)}`}</option>)}
          </select>
        </label>
      </div>
      {error && <Problem>{error}</Problem>}
      {tables && <DayResult tables={tables} />}
    </>
  );
}
