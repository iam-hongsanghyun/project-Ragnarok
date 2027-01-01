/** What the pages of procurement share: the list of names, the fields of a row and the buttons below. */
import React from 'react';
import type { WorkbookModel } from 'app/types';
import type { SeriesSummary } from '../api';
import type { Draft, Field } from '../logic/tables';
import type { Table } from '../useTable';

export function Header({ title, children }: { title: string; children: React.ReactNode }) {
  return <header className="constraints-workspace-section-header"><h3>{title}</h3><p>{children}</p></header>;
}

/** The years a run models, above the fields that refer to them. */
export function ModelledYears({ years }: { years: number[] }) {
  return (
    <p className="sg-setting-hint">
      {years.length > 1 ? `The run models the years ${years.join(', ')}. Each counts as its first year, repeated until the next one begins.` : 'The project has one modelled year: that of its first snapshot. Several are set in Multi-year planning.'}
    </p>
  );
}

/** The names of a table; one is open at a time. */
export function NameList({ label, names, open, onOpen, onAdd, onRemove }: {
  label: string; names: string[]; open: number; onOpen: (at: number) => void; onAdd: () => void; onRemove: () => void;
}) {
  return (
    <div className="forge-actions" role="group" aria-label={`${label}s`}>
      {names.map((n, i) => (
        <button key={i} type="button" className={`tb-btn${i === open ? '' : ' tb-btn--muted'}`} aria-pressed={i === open} onClick={() => onOpen(i)}>{n || '(no name)'}</button>
      ))}
      <button type="button" className="tb-btn" onClick={onAdd}>Add {label.toLowerCase()}</button>
      {names.length > 0 && <button type="button" className="tb-btn tb-btn--muted" onClick={onRemove}>Remove {names[open] || 'it'}</button>}
    </div>
  );
}

const listId = (f: Field) => (f.suggest ? `procurement-${f.suggest}` : undefined);

/** The input of one cell. An empty one says what it counts as. */
export function Cell({ field, label, value, onChange }: { field: Field; label: string; value: string; onChange: (value: string) => void }) {
  if (field.options && field.many) {
    const held = value.split(',').map((v) => v.trim()).filter(Boolean);
    return (
      <span className="forge-actions" role="group" aria-label={label}>
        {field.options.map(([v, text]) => (
          <button
            key={v} type="button" className={`tb-btn${held.includes(v) ? '' : ' tb-btn--muted'}`} aria-pressed={held.includes(v)}
            onClick={() => onChange((held.includes(v) ? held.filter((h) => h !== v) : [...held, v]).join(', '))}
          >{text}</button>
        ))}
        {held.length === 0 && <span className="sg-setting-hint">{field.blank}</span>}
      </span>
    );
  }
  if (field.options) {
    const needed = field.blank === 'needed';
    return (
      <select className="sg-select" aria-label={label} aria-required={needed || undefined} value={value} onChange={(e) => onChange(e.target.value)}>
        {needed && <option value="">choose</option>}
        {value && !field.options.some(([v]) => v === value) && <option value={value}>{value}</option>}
        {field.options.map(([v, text]) => <option key={v} value={v}>{text}</option>)}
      </select>
    );
  }
  return <input type="text" className="sg-text-input" aria-label={label} placeholder={field.blank} title={field.hint} list={listId(field)} value={value} onChange={(e) => onChange(e.target.value)} />;
}

export function Fields({ fields, row, onChange }: { fields: Field[]; row: Draft; onChange: (key: string, value: string) => void }) {
  return (
    <>
      {fields.map((f) => (
        <div className="sg-setting-row" key={f.key}>
          {f.many
            ? <div className="sg-setting-label">{f.label} <Cell field={f} label={f.label} value={row[f.key] ?? ''} onChange={(v) => onChange(f.key, v)} /></div>
            : <label className="sg-setting-label">{f.label} <Cell field={f} label={f.label} value={row[f.key] ?? ''} onChange={(v) => onChange(f.key, v)} /></label>}
          {f.hint && <p className="sg-setting-hint">{f.hint}</p>}
        </div>
      ))}
    </>
  );
}

/** Names that a cell may hold, offered while typing. */
export function Suggestions({ model, series, runs = [], groups = [], equipment = [] }: { model: WorkbookModel; series: SeriesSummary[]; runs?: string[]; groups?: string[]; equipment?: string[] }) {
  const names = (sheet: string) => (model[sheet] ?? []).map((r) => String(r.name ?? '')).filter(Boolean);
  const lists: [string, string[]][] = [
    ['series', series.map((s) => s.name)], ['profile', [...series.map((s) => s.name), ...names('generators')]], ['bus', names('buses')], ['run', runs], ['group', groups.filter(Boolean)], ['equipment', equipment],
  ];
  return <>{lists.map(([id, all]) => <datalist key={id} id={`procurement-${id}`}>{Array.from(new Set(all)).map((n) => <option key={n} value={n} />)}</datalist>)}</>;
}

/** Save, and what the server said. `about`: the sheets whose open points are listed. */
export function SaveBar({ table, about }: { table: Pick<Table, 'job' | 'changed' | 'stored' | 'save' | 'undo'>; about: string | string[] }) {
  const { job, changed } = table;
  const open = (table.stored?.problems ?? []).filter((p) => [about].flat().some((sheet) => p.includes(sheet)));
  return (
    <>
      <div className="forge-actions">
        <button type="button" className="run-button" disabled={job.busy || !changed} onClick={() => void table.save()}>{job.busy ? 'Saving...' : 'Save'}</button>
        {changed && <button type="button" className="tb-btn tb-btn--muted" disabled={job.busy} onClick={table.undo}>Undo changes</button>}
        {changed && <span className="sg-setting-hint">Not saved yet. A run uses what is saved.</span>}
      </div>
      {job.error && <p className="sg-setting-hint" role="alert">{job.error}</p>}
      {job.message && <p className="sg-setting-hint" role="status">{job.message}</p>}
      {!changed && open.length > 0 && <ul className="sg-setting-hint" aria-label="Open points">{open.map((p) => <li key={p}>{p}</li>)}</ul>}
    </>
  );
}
