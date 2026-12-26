/**
 * The rules of the market (`RAGNAROK_SimMarket`): every name a part of the market reads, what it means, what it may be, and what the project states.
 * What is not stated is shown as not stated, with what holds then; nothing is filled in.
 */
import React from 'react';
import { getMarketNames, type MarketName, type MarketNames } from './api';
import { Cell } from './Cell';
import {
  ACTORS, cellOf, entryOf, limits, MARKET, misfit, placed, removeRows, RESERVE, reserveName, rowsOf, setCell, spelled, stateMarket, text,
  type OnEdit, type Placed, type Sheets,
} from './ruleEdits';

const words = (list: string) => list.split(',').map((w) => w.trim()).filter(Boolean);
const named = (model: Sheets, sheet: string, column: string) => Array.from(new Set(rowsOf(model, sheet).map((r) => text(r[column])).filter(Boolean)));

/** The names of the project that fit, such as its actors; none: the entry takes free text. */
function fitting(entry: MarketName, model: Sheets): string[] | null {
  if (entry.from === 'actors') return named(model, ACTORS, 'actor');
  if (entry.from === 'carriers') return Array.from(new Set([...named(model, 'carriers', 'name'), ...named(model, 'generators', 'carrier')]));
  if (entry.from === 'bus_columns') return Array.from(new Set(rowsOf(model, 'buses').flatMap((r) => Object.keys(r)))).filter((c) => c !== 'name');
  return null;
}

interface Props { model: Sheets; onEdit: OnEdit }
/** The groups that PASA reads: what it checks, and the operator that is asked about a shortage. */
const ADEQUACY = ['adequacy', 'operator'];
export const AdequacyRulesCard = (props: Props) => <MarketRulesCard {...props} shows={(group) => ADEQUACY.includes(group)} rest={false} />;
/** Every other group, and the rows no group has. */
export const DayRulesCard = (props: Props) => <MarketRulesCard {...props} shows={(group) => !ADEQUACY.includes(group)} />;

/** `shows`: the groups on this card. `rest`: with the rows that no part of the market reads. */
export function MarketRulesCard({ model, onEdit, shows = () => true, rest = true }: Props & { shows?: (group: string) => boolean; rest?: boolean }) {
  const [list, setList] = React.useState<MarketNames | null>(null);
  const [error, setError] = React.useState<string | null>(null);
  const [added, setAdded] = React.useState<string[]>([]);
  React.useEffect(() => { getMarketNames().then(setList).catch((e: Error) => setError(e.message)); }, []);
  if (error) return <p className="msim-error" role="alert">{error}</p>;
  if (!list) return <p className="msim-note">Reading the list of rules.</p>;

  const rows = rowsOf(model, MARKET);
  const { names } = list;
  const missing = names.filter((n) => shows(n.group) && n.need === 'yes' && !rows.some((r) => text(r.name) === n.name && text(r.value) !== ''));
  const other = !rest ? [] : placed(rows, (r) => !entryOf(names, text(r.name)));
  const products = Array.from(new Set([
    ...rows.map((r) => (entryOf(names, text(r.name)) ? reserveName(text(r.name))?.product ?? '' : '')).filter(Boolean), ...added,
  ]));
  const table = (entries: MarketName[], rename = (n: string) => n) => (
    <table className="msim-table">
      <thead><tr><th>Rule</th><th>Value</th><th>Unit</th><th>From date</th><th>Source</th><th /></tr></thead>
      <tbody>{entries.map((e) => <NameRows key={rename(e.name)} name={rename(e.name)} entry={e} rows={placed(rows, (r) => text(r.name) === rename(e.name))} model={model} onEdit={onEdit} />)}</tbody>
    </table>
  );
  return (
    <>
      {missing.length > 0 && <p className="msim-warning" role="status">No run starts until these are stated: {missing.map((n) => n.name).join(', ')}.</p>}
      {list.groups.filter((g) => shows(g.group)).map((g) => {
        const mine = names.filter((n) => n.group === g.group);
        const stated = rows.filter((r) => entryOf(names, text(r.name))?.group === g.group).length;
        const reserve = mine.filter((n) => n.name.startsWith(RESERVE));
        return (
          <Fold key={g.group} title={g.title} note={stated ? `${stated} stated` : 'nothing stated'} open={stated > 0 || mine.some((n) => n.need === 'yes')}>
            {table(mine.filter((n) => n.product !== 'only'))}
            {reserve.length > 0 && (
              <>
                {products.map((p) => (
                  <div key={p} aria-label={`Reserve product ${p}`} className="msim-table-block">
                    <h5 className="msim-sub">Reserve product {p}</h5>
                    {table(reserve.filter((n) => n.product !== 'never'), (n) => `${RESERVE}${p}.${n.slice(RESERVE.length)}`)}
                  </div>
                ))}
                <label className="msim-field"><span>Add a reserve product</span>
                  <Cell label="Name of a reserve product" value="" onCommit={(p) => setAdded([...added, p])} check={(p) => (products.includes(p) ? `${p} is there` : null)} />
                </label>
              </>
            )}
          </Fold>
        );
      })}
      {other.length > 0 && <OtherRows note="No part of the market reads these rows." rows={other} columns={['name', 'value', 'from_date']} onRemove={(at) => onEdit(MARKET, removeRows([at]))} />}
    </>
  );
}

export function Fold({ title, note, open, children }: { title: string; note: string; open: boolean; children: React.ReactNode }) {
  // Open as it is first drawn; after that it is the user's, so a rule that is removed does not close it.
  const [shown, setShown] = React.useState(open);
  return (
    <details open={shown} onToggle={(e) => setShown(e.currentTarget.open)}>
      <summary className="msim-summary"><strong>{title}</strong> <span className="msim-note">{note}</span></summary>
      {children}
    </details>
  );
}

/** Rows that no rule here shows: they stay unless the user removes them. */
export function OtherRows({ note, rows, columns, onRemove }: { note: string; rows: Placed[]; columns: string[]; onRemove: (at: number) => void }) {
  return (
    <div aria-label="Other rows" className="msim-table-block">
      <p className="msim-note">{note}</p>
      <table className="msim-table msim-table--narrow">
        <tbody>
          {rows.map(({ at, row }) => (
            <tr key={at}>
              <td>Row {at + 1}</td>
              {columns.map((c) => <td key={c}>{text(row[c])}</td>)}
              <td className="msim-actions"><button type="button" className="ghost-button sm" aria-label={`Remove row ${at + 1}`} onClick={() => onRemove(at)}>Remove</button></td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** A name with all its rows: one from the beginning, and one for each date from which another value holds. */
function NameRows({ name, entry, rows, model, onEdit }: { name: string; entry: MarketName; rows: Placed[]; model: Sheets; onEdit: OnEdit }) {
  const [from, setFrom] = React.useState<string | null>(null);
  const since = (p: Placed) => text(p.row.from_date).slice(0, 10);
  const sorted = [...rows].sort((a, b) => since(a).localeCompare(since(b)));
  const twice = sorted.some((p, i) => i > 0 && since(p) === since(sorted[i - 1]));
  const limit = limits(entry);
  const about = (
    <td rowSpan={Math.max(rows.length, 1) + (from === null ? 0 : 1)}>
      <strong>{name}</strong>
      <div className="msim-note">{entry.about}{limit && ` ${limit[0].toUpperCase()}${limit.slice(1)}.`}</div>
      {entry.need === 'yes' && <div className="msim-note">Must be stated.</div>}
      {entry.when && <div className="msim-note">Must be stated when {entry.when}.</div>}
      {entry.unstated && <div className="msim-note">Not stated: {entry.unstated}.</div>}
      {twice && <div className="msim-wrong" role="alert">Two rows hold from the same date.</div>}
      {rows.length > 0 && from === null && <button type="button" className="msim-link" aria-label={`Another value of ${name} from a date`} onClick={() => setFrom('')}>Another value from a date</button>}
    </td>
  );
  const value = (label: string, now: unknown, onCommit: (typed: string) => void, disabled = false) =>
    <ValueCell label={label} entry={entry} now={now} options={fitting(entry, model)} onCommit={onCommit} disabled={disabled} />;
  return (
    <>
      {rows.length === 0 && (
        <tr>
          {about}
          <td>{value(name, '', (v) => onEdit(MARKET, stateMarket(name, entry, v)))}</td>
          <td>{entry.unit}</td><td colSpan={3} className="msim-note">Not stated</td>
        </tr>
      )}
      {sorted.map((p, i) => {
        const at = since(p);
        const label = at ? `${name} from ${at}` : name;
        const wrong = misfit(entry, p.row.value);
        const set = (column: string) => (v: string) => onEdit(MARKET, setCell(p.at, column, v));
        return (
          <tr key={p.at}>
            {i === 0 && about}
            <td>
              {value(label, p.row.value, (v) => onEdit(MARKET, setCell(p.at, 'value', cellOf(entry, v))))}
              {text(p.row.value) === '' && <div className="msim-note">Not stated</div>}
              {wrong && <div className="msim-wrong" role="alert">{wrong}</div>}
            </td>
            <td><Cell label={`Unit of ${label}`} value={text(p.row.unit)} placeholder={entry.unit} onCommit={set('unit')} className="msim-short" /></td>
            <td><Cell label={`Date of ${label}`} type="date" value={at} onCommit={set('from_date')} />{!at && <div className="msim-note">From the beginning</div>}</td>
            <td><Cell label={`Source of ${label}`} value={text(p.row.source)} onCommit={set('source')} /></td>
            <td className="msim-actions"><button type="button" className="ghost-button sm" aria-label={`Remove ${label}`} onClick={() => onEdit(MARKET, removeRows([p.at]))}>Remove</button></td>
          </tr>
        );
      })}
      {from !== null && (
        <tr>
          {rows.length === 0 && <td />}
          <td>{value(`New value of ${name}`, '', (v) => { void onEdit(MARKET, stateMarket(name, entry, v, from)); setFrom(null); }, !from)}</td>
          <td>{entry.unit}</td>
          <td><input type="date" aria-label={`New date of ${name}`} value={from} onChange={(e) => setFrom(e.target.value)} /></td>
          <td className="msim-note">{from ? 'State its value' : 'State the date first'}</td>
          <td className="msim-actions"><button type="button" className="ghost-button sm" onMouseDown={(e) => e.preventDefault()} onClick={() => setFrom(null)}>Cancel</button></td>
        </tr>
      )}
    </>
  );
}

function ValueCell({ label, entry, now, options, onCommit, disabled }: {
  label: string; entry: MarketName; now: unknown; options: string[] | null; onCommit: (typed: string) => void; disabled: boolean;
}) {
  const value = spelled(entry, now);
  if (entry.many && options) {
    const chosen = words(value);
    return (
      <div className="msim-row" role="group" aria-label={label}>
        {Array.from(new Set([...options, ...chosen])).map((o) => (
          <label key={o} className="msim-check">
            <input type="checkbox" disabled={disabled} checked={chosen.includes(o)} onChange={(e) => onCommit((e.target.checked ? [...chosen, o] : chosen.filter((c) => c !== o)).join(', '))} />
            {o}{options.includes(o) ? '' : ' (not in the project)'}
          </label>
        ))}
      </div>
    );
  }
  const known = entry.kind === 'yesno' ? ['yes', 'no'] : entry.choices?.map((c) => c.value) ?? options;
  if (!known) return <Cell label={label} value={value} disabled={disabled} check={(v) => misfit(entry, v)} onCommit={onCommit} className={entry.kind === 'text' ? undefined : 'msim-number'} />;
  const about = entry.choices?.find((c) => c.value === value)?.about;
  return (
    <>
      <select aria-label={label} value={value} disabled={disabled} onChange={(e) => onCommit(e.target.value)}>
        <option value="">Not stated</option>
        {value && !known.includes(value) && <option value={value}>{value} (does not fit)</option>}
        {known.map((o) => <option key={o} value={o} title={entry.choices?.find((c) => c.value === o)?.about}>{o}</option>)}
      </select>
      {about && <div className="msim-note">{about}</div>}
    </>
  );
}
