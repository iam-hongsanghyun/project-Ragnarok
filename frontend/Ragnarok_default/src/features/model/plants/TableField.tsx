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

interface Props {
  field: PlantField;
  rows: TableRow[];
  buses: GridRow[];
  onChange: (rows: TableRow[]) => void;
}

export function TableField({ field, rows, buses, onChange }: Props) {
  const columns = field.columns ?? [];
  const noun = columns[0]?.label ?? 'Row';                                     // the first column names the row ("Dam")
  const setCell = (i: number, key: string, v: unknown) => onChange(rows.map((r, k) => {
    if (k === i) return { ...r, [key]: v };
    const renamed = key === 'name' ? Object.fromEntries(columns.filter((c) => c.kind === 'row' && r[c.key] && r[c.key] === rows[i].name).map((c) => [c.key, v])) : {};
    return { ...r, ...renamed };                                               // a renamed dam stays the downstream dam of the others
  }));
  const add = () => onChange([...rows, Object.fromEntries(columns.map((c) => [c.key, c.default ?? '']))]);
  const remove = (i: number) => onChange(rows.filter((_, k) => k !== i).map((r) => ({
    ...r, ...Object.fromEntries(columns.filter((c) => c.kind === 'row' && r[c.key] && r[c.key] === rows[i].name).map((c) => [c.key, ''])),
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
      const names = c.kind === 'bus' ? buses.map((b) => stringValue(b.name)) : rows.filter((_, k) => k !== i).map((r) => String(r.name ?? '')).filter(Boolean);
      const chosen = String(value ?? '');
      control = (
        <select id={id} className="ss-input" value={chosen} onChange={onText}>
          <option value="">{c.blank ? `(${c.blank})` : '(none)'}</option>
          {(chosen && !names.includes(chosen) ? [chosen, ...names] : names).map((n) => <option key={n} value={n}>{n}</option>)}
        </select>
      );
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
          <legend>{String(row.name || `${noun} ${i + 1}`)}</legend>
          <div className="cmp-grid">{columns.map((c) => cell(row, i, c))}</div>
          <div className="cmp-actions"><button type="button" className="ghost-button sm" aria-label={`Remove ${noun.toLowerCase()} ${String(row.name || i + 1)}`} onClick={() => remove(i)}>Remove</button></div>
        </fieldset>
      ))}
      <div className="cmp-actions"><button type="button" className="ghost-button sm" onClick={add}>{`Add ${noun.toLowerCase()}`}</button></div>
    </section>
  );
}
