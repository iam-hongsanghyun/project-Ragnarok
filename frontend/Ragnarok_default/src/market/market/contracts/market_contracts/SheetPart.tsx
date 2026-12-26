/** One of the sheets: its rows with what is wrong in them, a row opened with all its columns, and a new one. */
import React from 'react';
import { Cell } from 'market/market/rules/market_rules/Cell';
import { Fold } from 'market/market/rules/market_rules/MarketRulesCard';
import { text } from 'market/market/rules/market_rules/ruleEdits';
import type { Contracts, Field, Kind, Sheet, SheetRow } from './api';

/** Plan a choice and make its edits; the answer is why it was refused, or nothing. */
export type Choose = (kind: Kind, choice: Record<string, unknown>) => Promise<string | null>;

const optionsOf = (field: Field, names: Contracts['names']) => (field.kind === 'choice' ? (field.choices ?? []).map((c) => c.value) : field.kind === 'name' ? names[field.from ?? ''] ?? [] : null);

/** The control of one cell. What the server refuses stays with its reason. */
function Value({ field, label, value, names, onCommit }: { field: Field; label: string; value: string; names: Contracts['names']; onCommit: (typed: string) => Promise<string | null> }) {
  const [why, setWhy] = React.useState<string | null>(null);
  const [typed, setTyped] = React.useState(value);
  React.useEffect(() => { setTyped(value); setWhy(null); }, [value]);
  const commit = (next: string) => { setTyped(next); void onCommit(next).then(setWhy); };
  const options = optionsOf(field, names);
  return (
    <>
      {options ? (
        <select aria-label={label} value={typed} onChange={(e) => commit(e.target.value)}>
          <option value="">{field.need || !field.unstated ? 'Not stated' : `Not stated: ${field.unstated}`}</option>
          {typed && !options.includes(typed) && <option value={typed}>{typed}</option>}
          {options.map((o) => <option key={o} value={o}>{o}</option>)}
        </select>
      ) : (
        <Cell label={label} value={typed} onCommit={commit} className={field.kind === 'number' || field.kind === 'year' ? 'msim-number' : undefined} options={field.kind === 'names' ? names[field.from ?? ''] : undefined} />
      )}
      {why && <span className="msim-wrong" role="alert">{why}</span>}
    </>
  );
}

const hint = (f: Field) => [f.about, f.when && `Needed when ${f.when}.`, f.unstated && `Blank: ${f.unstated}.`].filter(Boolean).join(' ');

function OpenRow({ sheet, row, names, choose }: { sheet: Sheet; row: SheetRow; names: Contracts['names']; choose: Choose }) {
  const fields = sheet.fields.filter((f) => !f.of || f.of === text(row.values.kind) || text(row.values[f.name]) !== '');
  return (
    <table className="msim-table" aria-label={`Row ${row.row} of ${sheet.title}`}>
      <tbody>
        {fields.map((f) => (
          <tr key={f.name}>
            <td>{f.title}{f.need && ' (needed)'}</td>
            <td><Value field={f} label={`${f.title}: row ${row.row} of ${sheet.title}`} value={text(row.values[f.name])} names={names} onCommit={(v) => choose('state', { sheet: sheet.id, row: row.row, values: { [f.name]: v } })} /></td>
            <td>{f.unit === '-' ? '' : f.unit}</td>
            <td className="msim-note">{hint(f)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/** A new row begins with the columns that tell it from the others. */
function NewRow({ sheet, names, choose, onMade }: { sheet: Sheet; names: Contracts['names']; choose: Choose; onMade: () => void }) {
  const [draft, setDraft] = React.useState<Record<string, string>>({});
  const [why, setWhy] = React.useState<string | null>(null);
  const keys = sheet.key.map((k) => sheet.fields.find((f) => f.name === k)).filter((f): f is Field => !!f);
  const add = async () => {
    const same = sheet.rows.find((r) => sheet.key.every((k) => text(r.values[k]) === text(draft[k])));
    if (same) { setWhy(`Row ${same.row} is this one`); return; }
    const refused = await choose('state', { sheet: sheet.id, values: draft });
    setWhy(refused);
    if (!refused) { setDraft({}); onMade(); }
  };
  return (
    <div className="msim-row">
      {keys.map((f) => {
        const options = optionsOf(f, names);
        const label = `New ${f.title}: ${sheet.title}`;
        const set = (v: string) => setDraft({ ...draft, [f.name]: v });
        return (
          <label key={f.name} className="msim-field"><span>{f.title}</span>
            {options
              ? <select aria-label={label} value={draft[f.name] ?? ''} onChange={(e) => set(e.target.value)}><option value="">Not stated</option>{options.map((o) => <option key={o} value={o}>{o}</option>)}</select>
              : <input aria-label={label} value={draft[f.name] ?? ''} onChange={(e) => set(e.target.value)} />}
          </label>
        );
      })}
      <button type="button" className="ghost-button sm" aria-label={`Add to ${sheet.title}`} disabled={!text(draft[sheet.key[0]])} onClick={() => void add()}>Add</button>
      {why && <span className="msim-wrong" role="alert">{why}</span>}
    </div>
  );
}

export function SheetPart({ sheet, names, choose }: { sheet: Sheet; names: Contracts['names']; choose: Choose }) {
  const [open, setOpen] = React.useState<number | null>(null);
  const wrong = sheet.rows.filter((r) => r.wrong.length).length;
  // The key and what a row needs say what it is; the rest is in the row when it is opened.
  const shown = sheet.fields.filter((f) => sheet.key.includes(f.name) || f.need);
  return (
    <Fold title={sheet.title} note={sheet.rows.length ? `${sheet.rows.length} row(s)${wrong ? `, ${wrong} with something to fix` : ''}` : 'nothing stated'} open={sheet.rows.length > 0}>
      <p className="msim-note">{sheet.about}</p>
      {sheet.rows.length > 0 && (
        <div className="msim-scroll-x">
          <table className="msim-table" aria-label={sheet.title}>
            <thead><tr>{shown.map((f) => <th key={f.name}>{f.title}</th>)}<th aria-label="Actions" /></tr></thead>
            <tbody>
              {sheet.rows.map((r) => (
                <React.Fragment key={r.row}>
                  <tr className={open === r.row ? 'is-open' : undefined}>
                    {shown.map((f) => <td key={f.name}>{text(r.values[f.name])}</td>)}
                    <td className="msim-actions">
                      <button type="button" className="ghost-button sm" aria-label={`Edit row ${r.row} of ${sheet.title}`} aria-expanded={open === r.row} onClick={() => setOpen(open === r.row ? null : r.row)}>{open === r.row ? 'Close' : 'Edit'}</button>
                      <button type="button" className="ghost-button sm" aria-label={`Remove row ${r.row} of ${sheet.title}`} onClick={() => { setOpen(null); void choose('remove', { sheet: sheet.id, row: r.row }); }}>Remove</button>
                    </td>
                  </tr>
                  {r.wrong.length > 0 && <tr><td colSpan={shown.length + 1}><p className="msim-warning" role="status">{r.wrong.join('\n')}</p></td></tr>}
                  {open === r.row && <tr><td colSpan={shown.length + 1}><OpenRow sheet={sheet} row={r} names={names} choose={choose} /></td></tr>}
                </React.Fragment>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <NewRow sheet={sheet} names={names} choose={choose} onMade={() => setOpen(sheet.rows.length + 1)} />
    </Fold>
  );
}
