/** What an actor or a parent company received, paid and has at the end of a year, and the payments behind it. */
import React from 'react';
import type { RunCardProps } from 'market/structure/stages/market_clock/cards';
import { RunTable } from 'market/structure/stages/market_clock/RunTable';
import { getStatements, type Statement, type YearStatements } from './api';

const money = (v: number | null) => (v === null ? '-' : v.toLocaleString('en-US', { maximumFractionDigits: 2 }));
const words = (reason: string) => { const t = reason.replace(/_/g, ' '); return t[0].toUpperCase() + t.slice(1); };
/** An actor and a parent company can have the same name. */
const PARENT = 'parent:';

export function StatementCard({ run, done }: RunCardProps) {
  const [year, setYear] = React.useState<number | undefined>(undefined);
  const [who, setWho] = React.useState('');
  const [found, setFound] = React.useState<YearStatements | null>(null);
  const [error, setError] = React.useState<string | null>(null);

  React.useEffect(() => { setYear(undefined); setWho(''); setFound(null); }, [run]);
  React.useEffect(() => {
    let live = true;
    getStatements(run, year)
      .then((s) => { if (live) { setFound(s); setError(null); } })
      .catch((e: Error) => { if (live) { setFound(null); setError(e.message); } });
    return () => { live = false; };
  }, [run, done, year]);

  if (error) return <p className="msim-error" role="alert">{error}</p>;
  if (!found) return <p className="msim-note">Reading...</p>;
  if (found.year === null) return <p className="msim-note">{found.note ?? 'No payments yet.'}</p>;
  const chosen = who.startsWith(PARENT) ? found.parents.find((s) => PARENT + s.actor === who) : found.actors.find((s) => s.actor === who);
  const shown = chosen ?? found.actors[0];
  return (
    <>
      <div className="msim-row">
        <label className="msim-field"><span>Year</span>
          <select aria-label="Year of the statement" value={found.year} onChange={(e) => setYear(Number(e.target.value))}>
            {found.years.map((y) => <option key={y} value={y}>{y}</option>)}
          </select>
        </label>
        <label className="msim-field"><span>Whose</span>
          <select aria-label="Whose statement" value={chosen ? who : shown?.actor} onChange={(e) => setWho(e.target.value)}>
            <optgroup label="Actors">{found.actors.map((s) => <option key={s.actor} value={s.actor}>{s.actor}</option>)}</optgroup>
            {found.parents.length > 0 && (
              <optgroup label="With the companies under it">{found.parents.map((s) => <option key={s.actor} value={PARENT + s.actor}>{s.actor} (group)</option>)}</optgroup>
            )}
          </select>
        </label>
      </div>
      {!found.closed && <p className="msim-warning">{found.year} is not finished: its yearly costs are not in here yet.</p>}
      {found.note && <p className="msim-warning">{found.note}.</p>}
      {shown && <StatementTable statement={shown} balances={!found.note} />}
      {(found.retired ?? []).filter((r) => shown?.members.includes(r.actor)).map((r) => (
        <p className="msim-note" key={r.asset}>{r.asset} ({r.actor}, {money(r.mw)} MW) closed in {found.year} by {r.rule}: a fixed cost of {money(r.fixed_cost_ends)} per year ends.</p>
      ))}
      <h4>Payments</h4>
      <RunTable run={run} done={done} table="ledger" filters={['payer', 'receiver', 'reason', 'subject']}
        columns={['time', 'payer', 'receiver', 'reason', 'subject', 'amount', 'quantity', 'unit']} />
    </>
  );
}

export function StatementTable({ statement: s, balances = true }: { statement: Statement; balances?: boolean }) {
  const reasons = Array.from(new Set([...Object.keys(s.received), ...Object.keys(s.paid)])).sort();
  const wrong = s.unexplained !== null && Math.abs(s.unexplained) > 1e-6 * Math.max(1, Math.abs(s.net));
  return (
    <>
      <div className="msim-scroll-x">
        <table className="msim-table">
          <thead><tr><th>Reason (currency)</th><th className="num">Received</th><th className="num">Paid</th></tr></thead>
          <tbody>
            {reasons.map((r) => <tr key={r}><td>{words(r)}</td><td className="num">{money(s.received[r] ?? null)}</td><td className="num">{money(s.paid[r] ?? null)}</td></tr>)}
            <tr><th>Net</th><td className="num" colSpan={2}><strong>{money(s.net)}</strong></td></tr>
          </tbody>
        </table>
      </div>
      {balances && <div className="msim-scroll-x">
        <table className="msim-table">
          <thead><tr><th>Balance (currency)</th><th className="num">Opening</th><th className="num">Closing</th></tr></thead>
          <tbody>
            <tr><td>Cash</td><td className="num">{money(s.opening.cash)}</td><td className="num">{money(s.closing.cash)}</td></tr>
            <tr><td>Debt</td><td className="num">{money(s.opening.debt)}</td><td className="num">{money(s.closing.debt)}</td></tr>
          </tbody>
        </table>
      </div>}
      {s.members.length > 1 && <p className="msim-note">{s.members.join(', ')} together; payments between them are left out.</p>}
      {balances && s.unexplained === null && <p className="msim-note">No cash account in RAGNAROK_Sim_state_accounts for {s.members.length > 1 ? 'all of them' : s.actor}, so the balances are not checked.</p>}
      {wrong && <p className="msim-error" role="alert">The balances and the payments differ by {money(s.unexplained)}.</p>}
    </>
  );
}
