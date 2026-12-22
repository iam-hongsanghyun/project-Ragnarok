/**
 * TableField — a composite field that is a list of rows with their own columns (the dams of a hydro cascade), one card per row.
 *
 * The columns come from the backend type catalogue like every other field, so units, help and what a blank means are never written here.
 * A `row` column picks another row of the same table (the downstream dam); a `series` column takes one number, one value per snapshot
 * (pasted from a spreadsheet column) or `sheet:column` to copy a time-series column of the model.
 */
import React from 'react';
import type { GridRow } from 'lib/types';
import { stringValue } from 'lib/utils/helpers';
import type { PlantField } from 'features/model/plants/api';

export type TableRow = Record<string, unknown>;

/** A `series` entry as the backend takes it: a number, a list (one value per snapshot) or a `{sheet, column}` reference. */
export function parseSeries(raw: unknown): { value?: unknown; error?: string } {
  if (typeof raw !== 'string') return { value: raw };                          // stored reference, list or number kept as it is
  const text = raw.trim();
  if (text === '') return {};
  const ref = /^([^:]+):(.+)$/.exec(text);
  if (ref) return { value: { sheet: ref[1].trim(), column: ref[2].trim() } };
  const values = text.split(/[\s,;]+/).filter(Boolean).map(Number);
  if (values.some((v) => !Number.isFinite(v))) return { error: 'must be a number, one number per snapshot, or sheet:column.' };
  return { value: values.length === 1 ? values[0] : values };
}

/** A series that is not plain text in the box (stored in the model, or a list), in words; null when the box shows it. */
function seriesSummary(v: unknown): string | null {
  if (Array.isArray(v)) return `${v.length} values`;
  if (v && typeof v === 'object') {
    const r = v as { stored?: string; sheet?: string; column?: string };
    return r.stored ? `series in generators-p_set, column ${r.stored}` : `column ${r.column} of sheet ${r.sheet}`;
  }
  return null;
}

const refersTo = (f: PlantField, table: string): boolean => f.kind === 'row' && f.of === table;

/**
 * The form values after table `key` got `rows`. A renamed row is followed by everything that names it. A removed one takes along the rows of other tables
 * that name it (a transition to a configuration that is gone) and empties the single fields that do.
 */
export function withTable(fields: PlantField[], values: Record<string, unknown>, key: string, rows: TableRow[]): Record<string, unknown> {
  const out: Record<string, unknown> = { ...values, [key]: rows };
  const before = ((values[key] as TableRow[] | undefined) ?? []).map((r) => String(r.name ?? ''));
  const after = rows.map((r) => String(r.name ?? ''));
  const at = before.findIndex((n, i) => n !== after[i]);
  const old = before[at];
  if (at < 0 || !old || before.filter((n) => n === old).length > 1) return out;
  const renamed = after.length === before.length ? after[at] : null;
  if (renamed === null && after.length > before.length) return out;
  for (const f of fields) {
    if (refersTo(f, key) && values[f.key] === old) out[f.key] = renamed ?? '';
    const columns = f.kind === 'table' && f.key !== key ? (f.columns ?? []).filter((c) => refersTo(c, key)) : [];
    if (columns.length === 0) continue;
    const others = (values[f.key] as TableRow[] | undefined) ?? [];
    out[f.key] = renamed === null
      ? others.filter((r) => !columns.some((c) => r[c.key] === old))
      : others.map((r) => ({ ...r, ...Object.fromEntries(columns.filter((c) => r[c.key] === old).map((c) => [c.key, renamed])) }));
  }
  return out;
}

/** The choices of a `row` field that picks from another table. */
export const rowNames = (f: PlantField, values: Record<string, unknown>): string[] =>
  [...((values[f.of ?? ''] as TableRow[] | undefined) ?? []).map((r) => String(r.name ?? '')).filter(Boolean), ...(f.also ?? [])];

export function RowSelect({ id, field, value, names, onChange }: { id: string; field: PlantField; value: unknown; names: string[]; onChange: (v: string) => void }) {
  const chosen = String(value ?? '');
  return (
    <select id={id} className="ss-input" value={chosen} onChange={(e) => onChange(e.target.value)}>
      <option value="">{field.blank ? `(${field.blank})` : '(none)'}</option>
      {(chosen && !names.includes(chosen) ? [chosen, ...names] : names).map((n) => <option key={n} value={n}>{n}</option>)}
    </select>
  );
}

interface Props {
  field: PlantField;
  rows: TableRow[];
  buses: GridRow[];
  /** All values of the form, for a column that picks from another table. */
  values?: Record<string, unknown>;
  onChange: (rows: TableRow[]) => void;
}

export function TableField({ field, rows, buses, values = {}, onChange }: Props) {
  const columns = field.columns ?? [];
  const noun = field.noun ?? columns[0]?.label ?? 'Row';                       // the first column names the row ("Dam")
  const own = (c: PlantField) => c.kind === 'row' && !c.of;
  const ends = columns.filter((c) => c.kind === 'row' && c.of).slice(0, 2);
  /** The name of a row; a row without one is named by the two rows it links ("a → b"). */
  const title = (row: TableRow, i: number) => String(row.name || (!columns.some((c) => c.key === 'name') && ends.some((c) => row[c.key]) ? ends.map((c) => row[c.key] || '?').join(' → ') : `${noun} ${i + 1}`));
  const setCell = (i: number, key: string, v: unknown) => onChange(rows.map((r, k) => {
    if (k === i) return { ...r, [key]: v };
    const renamed = key === 'name' ? Object.fromEntries(columns.filter((c) => own(c) && r[c.key] && r[c.key] === rows[i].name).map((c) => [c.key, v])) : {};
    return { ...r, ...renamed };                                               // a renamed dam stays the downstream dam of the others
  }));
  const add = () => onChange([...rows, Object.fromEntries(columns.map((c) => [c.key, c.default ?? '']))]);
  const remove = (i: number) => onChange(rows.filter((_, k) => k !== i).map((r) => ({
    ...r, ...Object.fromEntries(columns.filter((c) => own(c) && r[c.key] && r[c.key] === rows[i].name).map((c) => [c.key, ''])),
  })));

  const cell = (row: TableRow, i: number, c: PlantField) => {
    const id = `cmp-${field.key}-${i}-${c.key}`;
    const value = row[c.key];
    const onText = (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>) => setCell(i, c.key, e.target.value);
    if (c.kind === 'bool') {
      return <label key={c.key} className="cmp-field cmp-field--check" title={c.help}><input type="checkbox" checked={Boolean(value)} onChange={(e) => setCell(i, c.key, e.target.checked)} /><span>{c.label}</span></label>;
    }
    let control: React.ReactNode;
    if (c.kind === 'bus' || c.kind === 'row') {
      const names = c.kind === 'bus' ? buses.map((b) => stringValue(b.name)) : c.of ? rowNames(c, values)
        : rows.filter((_, k) => k !== i).map((r) => String(r.name ?? '')).filter(Boolean);
      control = <RowSelect id={id} field={c} value={value} names={names} onChange={(v) => setCell(i, c.key, v)} />;
    } else if (c.kind === 'series') {
      const summary = seriesSummary(value);
      control = summary
        ? <span className="cmp-series"><span id={id}>{summary}</span> <button type="button" className="ghost-button sm" onClick={() => setCell(i, c.key, '')}>Replace</button></span>
        : <textarea id={id} className="ss-input" rows={1} value={String(value ?? '')} placeholder="one number, one per snapshot, or sheet:column" onChange={onText} />;
    } else {
      control = <input id={id} className="ss-input" type={c.kind === 'number' ? 'number' : 'text'} step="any" min={c.min} value={String(value ?? '')} placeholder={c.blank} onChange={onText} />;
    }
    return <label key={c.key} className="cmp-field" htmlFor={id} title={c.help}><span>{c.label}{c.unit ? ` (${c.unit})` : ''}</span>{control}</label>;
  };

  return (
    <section className="cmp-section" data-testid={`table-${field.key}`}>
      <h4>{field.label}</h4>
      {field.help && <p className="cmp-note">{field.help}</p>}
      {rows.map((row, i) => (
        // eslint-disable-next-line react/no-array-index-key -- a row has no identity but its place; its name is being typed
        <fieldset key={i} className="cmp-tablerow">
          <legend>{title(row, i)}</legend>
          <div className="cmp-grid">{columns.map((c) => cell(row, i, c))}</div>
          <div className="cmp-actions"><button type="button" className="ghost-button sm" aria-label={`Remove ${noun.toLowerCase()} ${row.name ? String(row.name) : title(row, i) === `${noun} ${i + 1}` ? i + 1 : title(row, i)}`} onClick={() => remove(i)}>Remove</button></div>
        </fieldset>
      ))}
      <div className="cmp-actions"><button type="button" className="ghost-button sm" onClick={add}>{`Add ${noun.toLowerCase()}`}</button></div>
    </section>
  );
}
