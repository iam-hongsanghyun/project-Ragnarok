/** The instruments that work together, once for each target and first year they are stated for, with what is still missing. */
import React from 'react';
import { text } from '../market_rules/ruleEdits';
import type { Block, Instrument, Kind, Policies, PolicyRow, Target } from './api';

/** Make a choice about the set that is shown; the answer is why it was refused, or `null`. */
export type Choose = (kind: Kind, choice: Record<string, unknown>) => Promise<string | null>;
type AboutIds = (ids: string[]) => React.ReactNode;

export const words = (name: string) => { const t = name.replace(/_/g, ' '); return t.charAt(0).toUpperCase() + t.slice(1); };
const KIND: Record<string, string> = { all: 'All', carrier: 'Technology', type: 'Type of company', actor: 'Company', project: 'Project', plant: 'Plant' };
const LOAN: Record<string, string> = { stated: 'Loan terms stated', from_risk: 'Loan terms from risk' };
const list = (names: readonly string[]) => names.map(words).join(', ');

/** For whom and from when: what tells rows of one instrument apart. */
interface Place { applies_to: string; from_year: string; to_year: string }
const placeOf = (r: PolicyRow): Place => ({ applies_to: text(r.applies_to), from_year: text(r.from_year), to_year: text(r.to_year) });
const keyOf = (p: Place) => `${p.applies_to}\n${p.from_year}`;

export function BlockPart({ block, said, choose, about }: { block: Block; said: Policies; choose: Choose; about: AboutIds }) {
  const [draft, setDraft] = React.useState<Place | null>(null);
  const parts = said.instruments.filter((i) => i.block === block.block);
  const rows = said.rows.filter((r) => r.block === block.block && text(r.applies_to));
  const places = Array.from(new Map(rows.map((r) => [keyOf(placeOf(r)), placeOf(r)])).values());
  const stated = draft !== null && places.some((p) => keyOf(p) === keyOf(draft));
  React.useEffect(() => { if (stated) setDraft(null); }, [stated]);
  const lacking = new Map<string, string[]>();
  for (const p of said.projects) {
    const missing = p.missing[block.block];
    if (missing) lacking.set(list(missing), [...(lacking.get(list(missing)) ?? []), p.project]);
  }
  const plants = parts.every((p) => p.plants);
  return (
    <div className="msim-decision" role="group" aria-label={block.title}>
      <h5 className="msim-sub">{block.title}</h5>
      <p className="msim-note">{block.about}</p>
      {parts.length > 1 && <Needs block={block.block} said={said} />}
      {Array.from(lacking).map(([missing, projects]) => (
        <p key={missing} className="msim-warning" role="status">Still missing for {Array.from(new Set(projects)).join(', ')}: {missing}.</p>
      ))}
      {places.map((p) => (
        <Entry key={keyOf(p)} block={block} parts={parts} place={p} rows={rows.filter((r) => keyOf(placeOf(r)) === keyOf(p))} targets={said.targets.filter((t) => plants || !t.plants)}
          said={said} choose={choose} about={about} />
      ))}
      {draft && !stated && (
        <Entry block={block} parts={parts} place={draft} rows={[]} targets={said.targets.filter((t) => plants || !t.plants)} said={said} choose={choose} about={about}
          onPlace={setDraft} onCancel={() => setDraft(null)} />
      )}
      {(!draft || stated) && (
        <div><button type="button" className="ghost-button sm" aria-label={`Add ${block.title}`} onClick={() => setDraft({ applies_to: places.length ? '' : 'all', from_year: '', to_year: '' })}>
          {places.length ? 'Add for another target or other years' : 'Add'}
        </button></div>
      )}
    </div>
  );
}

/** What the block needs, where it is not the same for every project. */
function Needs({ block, said }: { block: string; said: Policies }) {
  const own = said.asks.map((a) => ({ ...a, use: a.blocks[block] }));
  if (own.every((a) => list(a.use.needed) === list(own[0].use.needed))) return <p className="msim-note">Works only with {list(own[0].use.needed)}.</p>;
  return (
    <>
      {own.map((a) => (
        <p key={a.loan_terms} className="msim-note">
          {LOAN[a.loan_terms] ?? words(a.loan_terms)} ({a.projects.length ? a.projects.join(', ') : 'no project'}): needs {list(a.use.needed)}.{a.use.unused.length > 0 && ` Does not use ${list(a.use.unused)}.`}
        </p>
      ))}
    </>
  );
}

function Entry({ block, parts, place, rows, targets, said, choose, about, onPlace, onCancel }: {
  block: Block; parts: Instrument[]; place: Place; rows: PolicyRow[]; targets: Target[]; said: Policies; choose: Choose; about: AboutIds;
  /** Only of an entry without rows yet. */
  onPlace?: (place: Place) => void; onCancel?: () => void;
}) {
  const [refused, setRefused] = React.useState<string | null>(null);
  const label = `${block.title} for ${place.applies_to || 'a new target'}${place.from_year ? ` from ${place.from_year}` : ''}`;
  const where = { applies_to: place.applies_to, from_year: place.from_year };
  const kinds = Array.from(new Set(targets.map((t) => t.kind)));
  const act = async (kind: Kind, choice: Record<string, unknown>) => setRefused(await choose(kind, { ...where, ...choice }));
  const move = async (to: Partial<Place>): Promise<string | null> => {
    if (onPlace) { onPlace({ ...place, ...to }); return null; }
    return choose('move', { instrument: block.block, ...where, to });
  };
  const switchTo = (instrument: string, on: boolean) => void act('switch', { instrument, active: on });
  const on = rows.filter((r) => r.on).length;
  return (
    <div className="msim-table-block" role="group" aria-label={`Rows: ${label}`}>
      <div className="msim-row">
        <label className="msim-field"><span>For</span>
          <select aria-label={`Target: ${label}`} value={place.applies_to} onChange={(e) => void move({ applies_to: e.target.value }).then(setRefused)}>
            {!place.applies_to && <option value="">Choose...</option>}
            {place.applies_to && !targets.some((t) => t.name === place.applies_to) && <option value={place.applies_to}>{place.applies_to} (not in the project)</option>}
            {kinds.map((k) => (
              <optgroup key={k} label={KIND[k] ?? words(k)}>{targets.filter((t) => t.kind === k).map((t) => <option key={t.name} value={t.name}>{t.name}</option>)}</optgroup>
            ))}
          </select>
        </label>
        <label className="msim-field"><span>From year</span><Field label={`From year: ${label}`} value={place.from_year} placeholder="any" className="msim-number" onCommit={(v) => move({ from_year: v })} /></label>
        <label className="msim-field"><span>To year</span><Field label={`To year: ${label}`} value={place.to_year} placeholder="any" className="msim-number" onCommit={(v) => move({ to_year: v })} /></label>
        {rows.length > 0 && (
          <label className="msim-check">
            <input type="checkbox" aria-label={`On: ${label}`} checked={on === rows.length} ref={(box) => { if (box) box.indeterminate = on > 0 && on < rows.length; }}
              onChange={(e) => switchTo(block.block, e.target.checked)} />On
          </label>
        )}
        {rows.length > 0 && <button type="button" className="ghost-button sm" aria-label={`Remove ${label}`} onClick={() => void act('values', { values: Object.fromEntries(rows.map((r) => [text(r.instrument), null])) })}>Remove</button>}
        {onCancel && <button type="button" className="ghost-button sm" onClick={onCancel}>Cancel</button>}
      </div>
      {refused && <p className="msim-error" role="alert">{refused}</p>}
      {place.applies_to ? (
        <table className="msim-table">
          <thead><tr><th>Instrument</th><th>Value</th><th>Unit</th><th>Real or nominal</th><th>Source</th>{parts.length > 1 && <th>On</th>}</tr></thead>
          <tbody>
            {parts.map((p) => {
              const row = rows.find((r) => text(r.instrument) === p.name);
              return (
                <Part key={p.name} part={p} row={row} label={`${words(p.name)} for ${place.applies_to}${place.from_year ? ` from ${place.from_year}` : ''}`} said={said} about={about}
                  onSwitch={parts.length > 1 ? (to) => switchTo(p.name, to) : undefined}
                  onState={(cells) => choose('values', { ...where, ...(row ? {} : { to_year: place.to_year }), ...cells })} />
              );
            })}
          </tbody>
        </table>
      ) : <p className="msim-note">Choose whom it is for, then state its values.</p>}
    </div>
  );
}

function Part({ part, row, label, said, about, onState, onSwitch }: {
  part: Instrument; row?: PolicyRow; label: string; said: Policies; about: AboutIds; onState: (cells: Record<string, unknown>) => Promise<string | null>; onSwitch?: (on: boolean) => void;
}) {
  const now = text(row?.value);
  const own = text(row?.unit) || (part.units.length === 1 ? part.units[0] : '');
  const [typed, setTyped] = React.useState(now);
  const [unit, setUnit] = React.useState(own);
  const [refused, setRefused] = React.useState<string | null>(null);
  React.useEffect(() => { setTyped(now); setUnit(own); setRefused(null); }, [now, own]);
  const options = part.kind === 'contract' ? said.contracts.map((c) => c.contract) : part.kind === 'actor' ? said.actors : null;
  /** What is refused stays in the field, so that it can be put right. */
  const state = async (value: string, inUnit: string) => {
    if (value.trim() === now && inUnit === own) { setTyped(now); setRefused(null); return; }
    if (value.trim() === '' && !row) { setRefused(null); return; }
    setRefused(await onState(value.trim() === '' ? { values: { [part.name]: null } } : { values: { [part.name]: value.trim() }, units: inUnit ? { [part.name]: inUnit } : {} }));
  };
  const more = (cells: Record<string, unknown>) => onState({ values: { [part.name]: now }, ...cells });
  const contract = part.kind === 'contract' ? said.contracts.find((c) => c.contract === now) : undefined;
  return (
    <tr>
      <td>
        <strong>{words(part.name)}</strong>{about(part.formulas)}
        <div className="msim-note">{part.about}{part.unstated && !row ? ` Not stated: ${part.unstated}.` : ''}</div>
      </td>
      <td>
        {options ? (
          <select aria-label={label} value={now} onChange={(e) => void state(e.target.value, own)}>
            <option value="">Not stated</option>
            {now && !options.includes(now) && <option value={now}>{now} (not in the project)</option>}
            {options.map((o) => <option key={o} value={o}>{o}</option>)}
          </select>
        ) : (
          <input
            aria-label={label} className="msim-number" value={typed} placeholder="Not stated" aria-invalid={refused ? true : undefined} onChange={(e) => setTyped(e.target.value)} onBlur={() => void state(typed, unit)}
            onKeyDown={(e) => { if (e.key === 'Enter') void state(typed, unit); if (e.key === 'Escape') { setTyped(now); setUnit(own); setRefused(null); } }}
          />
        )}
        {contract && <div className="msim-note">{[contract.kind, `${text(contract.price)} ${text(contract.price_unit)}`, `${text(contract.seller)} to ${text(contract.buyer)}`, contract.status].map(text).filter(Boolean).join(', ')}</div>}
        {(refused ?? row?.wrong) && <div className="msim-wrong" role="alert">{refused ?? row?.wrong}</div>}
      </td>
      <td>
        {part.units.length > 1 || (own && !part.units.includes(own)) ? (
          <select aria-label={`Unit: ${label}`} value={unit} onChange={(e) => { setUnit(e.target.value); if (typed.trim()) void state(typed, e.target.value); }}>
            {!unit && <option value="">Choose...</option>}
            {unit && !part.units.includes(unit) && <option value={unit}>{unit}</option>}
            {part.units.map((u) => <option key={u} value={u}>{u}</option>)}
          </select>
        ) : own}
      </td>
      <td>
        {part.rate && row && (
          <select aria-label={`Terms: ${label}`} value={text(row.terms)} onChange={(e) => void more({ terms: e.target.value }).then(setRefused)}>
            <option value="">As the finance of the project</option><option value="real">real</option><option value="nominal">nominal</option>
          </select>
        )}
      </td>
      <td>{row && <Field label={`Source: ${label}`} value={text(row.source)} onCommit={(v) => more({ source: v })} />}</td>
      {onSwitch && <td>{row && <input type="checkbox" aria-label={`On: ${label}`} checked={row.on === true} onChange={(e) => onSwitch(e.target.checked)} />}</td>}
    </tr>
  );
}

/** A cell that is written when it is left or Enter is pressed. What the server refuses stays, with the reason. */
function Field({ label, value, placeholder, className, onCommit }: { label: string; value: string; placeholder?: string; className?: string; onCommit: (typed: string) => Promise<string | null> }) {
  const [typed, setTyped] = React.useState(value);
  const [refused, setRefused] = React.useState<string | null>(null);
  React.useEffect(() => { setTyped(value); setRefused(null); }, [value]);
  const commit = async () => { setRefused(typed.trim() === value ? null : await onCommit(typed.trim())); };
  return (
    <span className="msim-cell">
      <input
        aria-label={label} value={typed} placeholder={placeholder} className={className} aria-invalid={refused ? true : undefined} onChange={(e) => setTyped(e.target.value)} onBlur={() => void commit()}
        onKeyDown={(e) => { if (e.key === 'Enter') void commit(); if (e.key === 'Escape') { setTyped(value); setRefused(null); } }}
      />
      {refused && <span className="msim-wrong" role="alert">{refused}</span>}
    </span>
  );
}
