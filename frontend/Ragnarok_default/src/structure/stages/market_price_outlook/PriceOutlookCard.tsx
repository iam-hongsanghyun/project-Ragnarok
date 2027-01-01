/**
 * The price that yearly decisions expect when no daily market has run: the days it is made of (`RAGNAROK_SimOutlookDays`), and the result of the
 * dispatch at cost. No day is chosen for the user.
 */
import React from 'react';
import { usePersistedState } from 'app/hooks/usePersistedState';
import { Cell } from 'market/market/rules/market_rules/Cell';
import { newRow, numberOf, placed, removeRows, rowsOf, setCell, text, type OnEdit, type Sheets } from 'market/market/rules/market_rules/ruleEdits';
import { getPriceOutlook, type OutlookYear, type PriceOutlook, type ProjectPrice } from './api';

export const DAYS = 'RAGNAROK_SimOutlookDays';
const DAY = /^\d\d-\d\d$/;
const notDay = (v: string) => (DAY.test(v) ? null : 'State a day such as 01-31, or remove the row');
const notWeight = (v: string) => ((numberOf(v) ?? 0) > 0 ? null : 'State a number above 0');
const price = (v: number | undefined) => (v === undefined ? '-' : v.toLocaleString('en-US', { maximumFractionDigits: 2 }));
const share = (v: number | null) => (v === null ? '-' : `${(v * 100).toFixed(1)} %`);
const whole = (v: number) => Math.round(v).toLocaleString('en-US');

/** Years typed with commas or blanks; null: something else is there. */
export function yearsOf(typed: string): number[] | null {
  const words = typed.split(/[\s,]+/).filter(Boolean);
  return words.every((w) => /^\d{4}$/.test(w)) ? words.map(Number) : null;
}

export function PriceOutlookCard({ model, onEdit }: { model: Sheets; onEdit: OnEdit }) {
  const [asked, setAsked] = usePersistedState<{ year: string; years: string }>('ui:market:price-outlook', { year: '', years: '' });
  const [found, setFound] = React.useState<PriceOutlook | null>(null);
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);
  const year = yearsOf(asked.year);
  const years = yearsOf(asked.years);
  const stated = rowsOf(model, DAYS).length > 0;

  const work = async () => {
    setBusy(true);
    setError(null);
    try {
      setFound(await getPriceOutlook(year![0], years!));
    } catch (e) {
      setFound(null);
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <p className="msim-note">
        Used by investment decisions where no simulated day and no stated price is there yet: LT without ST, LT of all years first, or the first year. Every plant
        offers its variable cost, and the chosen days are dispatched under the market rules.
      </p>
      <Days model={model} onEdit={onEdit} />
      <div className="msim-row">
        <label className="msim-field"><span>Year of the decision</span>
          <input type="number" value={asked.year} onChange={(e) => setAsked({ ...asked, year: e.target.value })} />
        </label>
        <label className="msim-field"><span>Years to look at</span>
          <input placeholder="start-up years" value={asked.years} onChange={(e) => setAsked({ ...asked, years: e.target.value })} />
        </label>
        <button type="button" className="tb-btn tb-btn--active" disabled={busy || !stated || year?.length !== 1 || years === null} onClick={() => void work()}>
          {busy ? 'Solving...' : 'Show the expected price'}
        </button>
      </div>
      {years === null && <p className="msim-wrong" role="alert">State years such as 2032, 2035.</p>}
      {error && <p className="msim-error" role="alert">{error}</p>}
      {found && (
        <>
          {found.projects.length > 0 && <Projects rows={found.projects} />}
          {found.years.map((y) => <Year key={y.year} found={y} />)}
          <ul className="msim-list">{found.notes.map((n) => <li key={n}>{n}</li>)}</ul>
        </>
      )}
    </>
  );
}

/** The rows of the sheet. One row without days means every day that has snapshots. */
function Days({ model, onEdit }: { model: Sheets; onEdit: OnEdit }) {
  const [draft, setDraft] = React.useState({ from: '', to: '', weight: '' });
  const rows = placed(rowsOf(model, DAYS), () => true);
  const every = rows.some(({ row }) => text(row.from) === '' && text(row.to) === '');
  const ready = DAY.test(draft.from) && DAY.test(draft.to) && notWeight(draft.weight) === null;
  const field = (key: 'from' | 'to' | 'weight', label: string) => (
    <label className="msim-field"><span>{label}</span><input value={draft[key]} onChange={(e) => setDraft({ ...draft, [key]: e.target.value.trim() })} /></label>
  );
  const add = async () => {
    await onEdit(DAYS, newRow({ from: draft.from, to: draft.to, weight: Number(draft.weight) }));
    setDraft({ from: '', to: '', weight: '' });
  };
  return (
    <>
      {rows.length === 0 && <p className="msim-warning" role="status">No days are stated. State the days that the price is made of.</p>}
      {rows.length > 0 && (
        <table className="msim-table msim-table--narrow">
          <thead><tr><th>From (MM-DD)</th><th>To (MM-DD)</th><th>Each day stands for (days)</th><th>Source</th><th /></tr></thead>
          <tbody>
            {rows.map(({ at, row }) => {
              const all = text(row.from) === '' && text(row.to) === '';
              const cell = (column: string, label: string, check?: (v: string) => string | null) => (
                <Cell label={`Days row ${at + 1}: ${label}`} value={text(row[column])} check={check} className="msim-short"
                  onCommit={(v) => onEdit(DAYS, setCell(at, column, column === 'weight' ? numberOf(v) : v))} />
              );
              return (
                <tr key={at}>
                  {all ? <td colSpan={2}>Every day that has snapshots</td> : <><td>{cell('from', 'from', notDay)}</td><td>{cell('to', 'to', notDay)}</td></>}
                  <td>{cell('weight', 'weight', notWeight)}</td>
                  <td>{cell('source', 'source')}</td>
                  <td className="msim-actions"><button type="button" className="ghost-button sm" aria-label={`Remove days row ${at + 1}`} onClick={() => onEdit(DAYS, removeRows([at]))}>Remove</button></td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
      {!every && (
        <div className="msim-row">
          {field('from', 'From (MM-DD)')}
          {field('to', 'To (MM-DD)')}
          {field('weight', 'Each day stands for (days)')}
          <button type="button" className="ghost-button sm" disabled={!ready} onClick={() => void add()}>Add period</button>
          {rows.length === 0 && <button type="button" className="ghost-button sm" onClick={() => void onEdit(DAYS, newRow({ weight: 1 }))}>Use every day</button>}
        </div>
      )}
    </>
  );
}

function Projects({ rows }: { rows: ProjectPrice[] }) {
  return (
    <table className="msim-table msim-table--narrow" aria-label="Projects">
      <thead><tr><th>Project</th><th>Company</th><th>First year</th><th className="num">Needed price</th><th className="num">Expected price</th></tr></thead>
      <tbody>
        {rows.map((r) => (
          <tr key={`${r.project} ${r.actor}`}>
            <td>{r.project}</td><td>{r.actor}</td><td>{r.start_year}</td>
            <td className="num">{r.needed_price === undefined ? 'cannot be built' : price(r.needed_price)}</td><td className="num">{price(r.expected_price)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function Year({ found }: { found: OutlookYear }) {
  const times = Array.from(new Set(found.by_time.map((r) => r.time))).sort();
  const at = (place: string | null, time: string) => found.by_time.find((r) => r.place === place && r.time === time)?.mean;
  const name = (place: string | null) => place ?? 'All places';
  return (
    <section className="msim-table-block" aria-label={`Expected price of ${found.year}`}>
      <h5 className="msim-sub">{found.year}: {found.days} days solved, prices in currency/MWh</h5>
      <div className="msim-scroll-x">
        <table className="msim-table msim-table--narrow">
          <thead><tr><th>Place</th><th className="num">Mean</th><th className="num">Lowest</th><th className="num">Highest</th>{times.map((t) => <th key={t} className="num">{t}</th>)}</tr></thead>
          <tbody>
            {found.prices.map((p) => (
              <tr key={name(p.place)}>
                <td>{name(p.place)}</td><td className="num">{price(p.mean)}</td><td className="num">{price(p.lowest)}</td><td className="num">{price(p.highest)}</td>
                {times.map((t) => <td key={t} className="num">{price(at(p.place, t))}</td>)}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <table className="msim-table msim-table--narrow">
        <thead><tr><th>Place</th><th>Price set by</th><th>Technology</th><th className="num">Share of hours</th><th className="num">Mean price then</th></tr></thead>
        <tbody>
          {found.set_by.map((s) => (
            <tr key={`${name(s.place)} ${s.asset}`}>
              <td>{name(s.place)}</td><td>{s.asset === 'shortage' ? 'Load not met' : s.asset || 'Storage, reserve or grid'}</td><td>{s.carrier}</td>
              <td className="num">{share(s.share)}</td><td className="num">{price(s.mean)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <table className="msim-table msim-table--narrow">
        <thead><tr><th>Technology</th><th className="num">MW</th><th className="num">Sold (MWh)</th><th className="num">Sold share of what it could give</th><th className="num">Share held back by the grid</th></tr></thead>
        <tbody>
          {found.technologies.map((t) => (
            <tr key={t.carrier}><td>{t.carrier}</td><td className="num">{whole(t.mw)}</td><td className="num">{whole(t.sold_mwh)}</td><td className="num">{share(t.sold_share)}</td><td className="num">{share(t.curtailed_share)}</td></tr>
          ))}
        </tbody>
      </table>
      {found.shortage_mwh > 0 && <p className="msim-warning" role="status">{whole(found.shortage_mwh)} MWh of load is not met.</p>}
    </section>
  );
}
