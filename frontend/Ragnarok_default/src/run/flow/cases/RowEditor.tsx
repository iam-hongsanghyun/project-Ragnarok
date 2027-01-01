/** One row of the model in a case: its columns, and a series of it. The pages of a module open the Model editor for this; the window of a case has no Model editor. */
import React from 'react';
import { TakeBack } from 'app/place/TakeBack';
import { getComponentSchema, getOrderedInputAttributes } from 'app/constants/pypsa_schema';
import type { GridRow } from 'app/types';
import { cellOf } from '../logic/cases';

const text = (v: unknown) => (v === null || v === undefined ? '' : String(v));
const same = (a: string, b: string) => a.trim() === b.trim() || (a.trim() !== '' && b.trim() !== '' && Number(a) === Number(b));

export interface RowEdit { sheet: string; row: GridRow; isNew: boolean; base: GridRow | null }
export interface RowEditorProps extends RowEdit {
  busy: boolean;
  onSave: (values: GridRow, series: { attribute: string; values: number[] } | null) => void;
  onRemove: () => void;
  onClose: () => void;
}

export function RowEditor({ sheet, row, isNew, base, busy, onSave, onRemove, onClose }: RowEditorProps) {
  const [draft, setDraft] = React.useState<Record<string, string>>(() => Object.fromEntries(Object.entries(row).map(([k, v]) => [k, text(v)])));
  const [shownKeys, setShown] = React.useState<string[]>(() => Array.from(new Set(['name', ...Object.keys(row), ...Object.keys(base ?? {})])));
  const [series, setSeries] = React.useState({ attribute: '', values: '' });
  const [error, setError] = React.useState<string | null>(null);
  const more = getOrderedInputAttributes(sheet).map((a) => a.attribute).filter((a) => !shownKeys.includes(a));
  const hourly = (getComponentSchema(sheet)?.attributes ?? []).filter((a) => a.status === 'input' && a.storage !== 'static').map((a) => a.attribute);
  const save = () => {
    if (!draft.name?.trim()) { setError('The row needs a name.'); return; }
    const words = series.values.split(/[\s,;]+/).filter(Boolean);
    if (words.some((w) => !Number.isFinite(Number(w)))) { setError('The values by hour must be numbers.'); return; }
    if (words.length > 0 && !series.attribute) { setError('Say which series the values by hour are.'); return; }
    setError(null);
    const values: GridRow = {};
    for (const [k, v] of Object.entries(draft)) if (isNew ? v.trim() !== '' : !same(v, text(row[k]))) values[k] = cellOf(v);
    if (isNew) values.name = draft.name.trim();
    onSave(values, words.length > 0 ? { attribute: series.attribute, values: words.map(Number) } : null);
  };
  return (
    <div className="case-window__over" role="dialog" aria-modal="true" aria-label={isNew ? `New row of ${sheet}` : `${text(row.name)} in ${sheet}`}>
      <div className="modal-card case-row-editor">
        <h3>{isNew ? `New row of ${sheet}` : `${text(row.name)} (${sheet})`}</h3>
        <div className="case-row-editor__fields">
          {shownKeys.map((k) => (
            <div key={k} className="sg-setting-row">
              <label className="sg-setting-label">{k} <input type="text" className="sg-text-input" aria-label={k} disabled={k === 'name' && !isNew} placeholder="blank" value={draft[k] ?? ''} onChange={(e) => setDraft({ ...draft, [k]: e.target.value })} /></label>
              {base && !same(text(base[k]), draft[k] ?? '') && <TakeBack label={k} was={text(base[k])} onBack={() => setDraft({ ...draft, [k]: text(base[k]) })} />}
            </div>
          ))}
          <div className="sg-setting-row">
            <label className="sg-setting-label">Another column{' '}
              <select className="sg-select" aria-label="Another column" value="" onChange={(e) => setShown([...shownKeys, e.target.value])}><option value="">choose</option>{more.map((a) => <option key={a} value={a}>{a}</option>)}</select>
            </label>
          </div>
          {hourly.length > 0 && (
            <div className="sg-setting-row">
              <label className="sg-setting-label">By hour{' '}
                <select className="sg-select" aria-label="Series by hour" value={series.attribute} onChange={(e) => setSeries({ ...series, attribute: e.target.value })}><option value="">no change</option>{hourly.map((a) => <option key={a} value={a}>{a}</option>)}</select>
              </label>
              {series.attribute && <textarea className="sg-text-input" rows={3} aria-label="Values by hour" placeholder="one value for each snapshot" value={series.values} onChange={(e) => setSeries({ ...series, values: e.target.value })} />}
            </div>
          )}
        </div>
        {error && <p className="sg-setting-hint" role="alert">{error}</p>}
        <div className="modal-actions">
          {!isNew && <button type="button" className="tb-btn tb-btn--muted" disabled={busy} onClick={onRemove}>Remove from the case</button>}
          <button type="button" className="tb-btn tb-btn--muted" disabled={busy} onClick={onClose}>Back</button>
          <button type="button" className="run-button" disabled={busy} onClick={save}>Put into the case</button>
        </div>
      </div>
    </div>
  );
}
