/** *Compare*: the inputs of a module as rows, the project and its cases as columns. A cell of a case is edited in place. */
import React from 'react';
import type { FlowPages } from 'app/shell/tabs/types';
import { compareCases, type CaseChange, type CaseRef, type CellValue, type CompareAnswer, type Spread } from '../api/flowApi';
import { cellOf } from '../logic/cases';
import type { FlowDefinition } from '../logic/types';

const said = (e: unknown) => (e instanceof Error ? e.message : String(e));
const shown = (v: unknown): string => (v === null || v === undefined ? '' : typeof v === 'object' ? JSON.stringify(v) : String(v));
const spread = (s: Spread | null | undefined): string => (!s ? 'none' : ['min', 'mean', 'max'].map((k) => {
  const v = s[k as 'min' | 'mean' | 'max'];
  return typeof v === 'number' ? v.toLocaleString(undefined, { maximumSignificantDigits: 5 }) : '-';
}).join(' / '));

function EditCell({ label, value, disabled, onChange }: { label: string; value: unknown; disabled: boolean; onChange: (v: CellValue) => void }) {
  const text = shown(value);
  const [typed, setTyped] = React.useState<string | null>(null);
  const commit = () => { if (typed !== null && typed !== text) onChange(cellOf(typed)); setTyped(null); };
  return (
    <input
      type="text" className="flow-input flow-input--sm" aria-label={label} placeholder="blank" disabled={disabled} value={typed ?? text}
      onChange={(e) => setTyped(e.target.value)} onBlur={commit}
      onKeyDown={(e) => {
        if (e.key === 'Enter') commit();
        if (e.key === 'Escape' && typed !== null) { e.stopPropagation(); e.nativeEvent.stopImmediatePropagation(); setTyped(null); }
      }}
    />
  );
}

export interface CompareTableProps {
  flow: FlowDefinition;
  groupId: string;
  pages?: FlowPages;
  busy: boolean;
  onChange: (caseId: string, change: { changes?: CaseChange[]; settings?: Record<string, unknown>; reset?: string[]; takeBack?: CaseRef[] }) => void;
  onAdd: (copyOf?: string) => void;
  onOpen: (caseId: string) => void;
  onOpenSeries: (caseId: string, place: { item: string; tab?: string }) => void;
}

export function CompareTable({ flow, groupId, pages, busy, onChange, onAdd, onOpen, onOpenSeries }: CompareTableProps) {
  const [all, setAll] = React.useState(false);
  const [found, setFound] = React.useState<CompareAnswer | null>(null);
  const [error, setError] = React.useState<string | null>(null);
  React.useEffect(() => {
    let live = true;
    compareCases(flow, groupId, all).then((a) => { if (live) { setFound(a); setError(null); } }).catch((e) => { if (live) setError(said(e)); });
    return () => { live = false; };
  }, [flow, groupId, all]);
  if (!found) return error ? <p className="sg-setting-hint" role="alert">{error}</p> : <p className="sg-setting-hint">Reading the cases...</p>;
  const { cases } = found;
  const back = (caseId: string, label: string, ref: CaseRef) => (
    <button type="button" className="case-mark__back" aria-label={`Take back ${label}`} title="Take the value of the project again" disabled={busy} onClick={() => onChange(caseId, { takeBack: [ref] })}>Take back</button>
  );
  const sheetName = (sheet: string) => pages?.sheets?.[sheet] ?? sheet;
  // rows that differ stand first
  const first = <T extends { rank: number }>(rows: T[]) => [...rows].sort((a, b) => a.rank - b.rank);
  const tables = first(found.tables.map((t) => ({
    ...t,
    rank: t.differs.length > 0 || t.rows.some((r) => Object.keys(r.stored).length > 0 || r.cells.some((c) => c.differs.length > 0)) ? 0 : 1,
    rows: first(t.rows.map((r) => ({
      ...r, rank: Object.keys(r.stored).length > 0 || r.cells.some((c) => c.differs.length > 0) ? 0 : 1,
      cells: first(r.cells.map((c) => ({ ...c, rank: c.differs.length > 0 || c.stored.length > 0 ? 0 : 1 }))),
    }))),
  })));
  const nothing = tables.length === 0 && found.series.length === 0 && found.settings.length === 0;
  return (
    <div className="case-compare">
      <div className="forge-actions">
        <button type="button" className="tb-btn" disabled={busy} onClick={() => onAdd()}>Add case</button>
        <label className="flow-check-row"><input type="checkbox" checked={all} onChange={(e) => setAll(e.target.checked)} /> Show all</label>
        <span className="sg-setting-hint">{all ? 'Everything the module has; what differs stands first.' : 'Only what differs from the project.'}</span>
      </div>
      {error && <p className="sg-setting-hint" role="alert">{error}</p>}
      {cases.filter((c) => c.problems.length + c.notes.length > 0).map((c) => (
        <ul key={c.id} className="sg-setting-hint" aria-label={`What ${c.name} reports`}>
          {c.problems.map((p) => <li key={p.text} role="alert"><strong>{c.name}:</strong> {p.text}</li>)}
          {c.notes.map((n) => <li key={n}><strong>{c.name}:</strong> {n}</li>)}
        </ul>
      ))}
      <div className="rows-scroll">
        <table className="sg-table case-compare__table" data-table="case-compare">
          <thead>
            <tr>
              <th>Input</th><th>Project</th>
              {cases.map((c) => (
                <th key={c.id}>
                  {c.name}{c.keptAt && <span className="sg-setting-hint"> keeps the values of {c.keptAt.slice(0, 10)}</span>}
                  <span className="forge-actions">
                    <button type="button" className="tb-btn tb-btn--muted" aria-label={`Open ${c.name} in Inputs`} disabled={busy} onClick={() => onOpen(c.id)}>Inputs</button>
                    <button type="button" className="tb-btn tb-btn--muted" aria-label={`Copy ${c.name}`} disabled={busy} onClick={() => onAdd(c.id)}>Copy</button>
                  </span>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {nothing && <tr><td colSpan={2 + cases.length}>No case differs from the project.</td></tr>}
            {tables.map((t) => (
              <React.Fragment key={t.sheet}>
                <tr className="case-compare__sheet"><td colSpan={2 + cases.length}><strong>{sheetName(t.sheet)}</strong></td></tr>
                {t.whole && <tr><td>The whole table</td><td />{cases.map((c) => <td key={c.id}>{t.differs.includes(c.id) ? <>Rows of its own {back(c.id, `${sheetName(t.sheet)}, ${c.name}`, { sheet: t.sheet })}</> : 'as the project'}</td>)}</tr>}
                {t.rows.map((r) => (
                  <React.Fragment key={JSON.stringify(r.row)}>
                    <tr data-compare-row={r.label}>
                      <td><strong>{r.label}</strong></td><td>{r.there.project ? '' : 'not there'}</td>
                      {cases.map((c) => (
                        <td key={c.id}>
                          {r.stored[c.id] === 'add' ? 'added ' : r.stored[c.id] === 'remove' ? 'removed ' : !r.there[c.id] ? 'not there ' : ''}
                          {r.stored[c.id] && (r.stored[c.id] !== 'change' || !r.there[c.id]) && back(c.id, `${r.label}, ${c.name}`, { sheet: t.sheet, row: r.row })}
                          {!r.stored[c.id] && r.there[c.id] && r.there.project && (
                            <button type="button" className="case-mark__back" aria-label={`Remove ${r.label}, ${c.name}`} title="Remove this row in this case" disabled={busy} onClick={() => onChange(c.id, { changes: [{ sheet: t.sheet, row: r.row, remove: true }] })}>Remove</button>
                          )}
                        </td>
                      ))}
                    </tr>
                    {r.cells.map((cell) => (
                      <tr key={cell.column} data-compare-cell={`${r.label}/${cell.column}`}>
                        <td className="case-compare__column">{cell.column}</td><td>{r.there.project ? shown(cell.project) || <span className="sg-setting-hint">blank</span> : ''}</td>
                        {cases.map((c) => (
                          <td key={c.id} className={cell.differs.includes(c.id) || cell.stored.includes(c.id) ? 'case-differs' : undefined}>
                            {r.there[c.id] && <EditCell label={`${r.label}, ${cell.column}, ${c.name}`} value={cell.cases[c.id]} disabled={busy} onChange={(v) => onChange(c.id, { changes: [{ sheet: t.sheet, row: r.row, values: { [cell.column]: v } }] })} />}
                            {cell.stored.includes(c.id) && r.stored[c.id] === 'change' && back(c.id, `${r.label}, ${cell.column}, ${c.name}`, { sheet: t.sheet, row: r.row, column: cell.column })}
                          </td>
                        ))}
                      </tr>
                    ))}
                  </React.Fragment>
                ))}
              </React.Fragment>
            ))}
            {found.series.length > 0 && <tr className="case-compare__sheet"><td colSpan={2 + cases.length}><strong>Series (least / mean / most)</strong></td></tr>}
            {first(found.series.map((s) => ({ ...s, rank: s.differs.length > 0 ? 0 : 1 }))).map((s) => {
              const place = pages?.series?.[s.sheet];
              return (
                <tr key={`${s.sheet}/${s.series}`}>
                  <td>{s.series} <span className="sg-setting-hint">{sheetName(s.sheet)}</span></td><td>{spread(s.project)}</td>
                  {cases.map((c) => (
                    <td key={c.id} className={s.differs.includes(c.id) ? 'case-differs' : undefined}>
                      {place ? <button type="button" className="case-mark__back" aria-label={`Open ${s.series} of ${c.name}`} title="Open the place where the series is edited" disabled={busy} onClick={() => onOpenSeries(c.id, place)}>{spread(s.cases[c.id])}</button> : spread(s.cases[c.id])}
                      {s.stored[c.id] && back(c.id, `${s.series}, ${c.name}`, { sheet: s.sheet, series: s.series })}
                    </td>
                  ))}
                </tr>
              );
            })}
            {found.settings.length > 0 && <tr className="case-compare__sheet"><td colSpan={2 + cases.length}><strong>Settings</strong></td></tr>}
            {first(found.settings.map((s) => ({ ...s, rank: s.differs.length > 0 ? 0 : 1 }))).map((s) => {
              const name = s.field ? `${s.setting}, ${s.field}` : s.setting;
              return (
                <tr key={name}>
                  <td>{name}</td><td>{shown(s.project)}</td>
                  {cases.map((c) => (
                    <td key={c.id} className={s.differs.includes(c.id) ? 'case-differs' : undefined}>
                      <EditCell
                        label={`${name}, ${c.name}`} value={s.cases[c.id]} disabled={busy || (typeof s.cases[c.id] === 'object' && s.cases[c.id] !== null)}
                        onChange={(v) => onChange(c.id, s.field ? { settings: { [s.setting]: { [s.field]: v } } } : v === null ? { reset: [s.setting] } : { settings: { [s.setting]: v } })}
                      />
                      {s.stored.includes(c.id) && back(c.id, `${name}, ${c.name}`, { setting: s.setting, ...(s.field ? { field: s.field } : {}) })}
                    </td>
                  ))}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}
