/** A result table of a run, page by page, with a value to look for in chosen columns. */
import React from 'react';
import { getTable, type Cell, type TablePage } from './api';

export const show = (v: Cell | undefined): string =>
  (v === null || v === undefined || v === '' ? '' : typeof v === 'number' ? v.toLocaleString('en-US', { maximumFractionDigits: 3, useGrouping: Math.abs(v) >= 10000 }) : v);

interface Props {
  run: string;
  /** Read again when this changes. */
  done: number;
  table: string;
  columns: string[];
  filters: string[];
  /** Only the rows with these values. */
  only?: Record<string, string>;
}

export function RunTable({ run, done, table, columns, filters, only }: Props) {
  const [draft, setDraft] = React.useState<Record<string, string>>({});
  const [where, setWhere] = React.useState<Record<string, string>>({});
  const [offset, setOffset] = React.useState(0);
  const [page, setPage] = React.useState<TablePage | null>(null);
  const [error, setError] = React.useState<string | null>(null);

  React.useEffect(() => { setOffset(0); }, [run, table]);
  React.useEffect(() => {
    let live = true;
    getTable(run, table, offset, { ...where, ...only })
      .then((p) => { if (live) { setPage(p); setError(null); } })
      .catch((e: Error) => { if (live) { setPage(null); setError(e.message); } });
    return () => { live = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [run, done, table, offset, where, JSON.stringify(only)]);

  const look = (event: React.FormEvent) => {
    event.preventDefault();
    setOffset(0);
    setWhere(Object.fromEntries(Object.entries(draft).map(([k, v]) => [k, v.trim()]).filter(([, v]) => v)));
  };
  const last = page ? page.offset + page.rows.length : 0;

  return (
    <div className="msim-table-block">
      <form className="msim-row" onSubmit={look}>
        {filters.map((name) => (
          <label key={name} className="msim-field">
            <span>{name}</span>
            <input value={draft[name] ?? ''} placeholder="all" aria-label={`${table}: ${name}`} onChange={(e) => setDraft({ ...draft, [name]: e.target.value })} />
          </label>
        ))}
        <button type="submit" className="ghost-button sm">Show</button>
      </form>
      {error && <p className="msim-error" role="alert">{error}</p>}
      {page && page.rows.length === 0 && <p className="msim-note">No rows.</p>}
      {page && page.rows.length > 0 && (
        <>
          <div className="msim-scroll-x">
            <table className="msim-table">
              <thead><tr>{columns.map((c) => <th key={c}>{c}</th>)}</tr></thead>
              <tbody>
                {page.rows.map((row, i) => (
                  <tr key={page.offset + i}>{columns.map((c) => <td key={c} className={typeof row[c] === 'number' ? 'num' : undefined}>{show(row[c])}</td>)}</tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="msim-row">
            <span className="msim-note">{page.offset + 1} to {last} of {page.total.toLocaleString('en-US')}</span>
            <button type="button" className="ghost-button sm" disabled={page.offset === 0} onClick={() => setOffset(Math.max(0, page.offset - page.limit))}>Earlier rows</button>
            <button type="button" className="ghost-button sm" disabled={last >= page.total} onClick={() => setOffset(last)}>Later rows</button>
          </div>
        </>
      )}
    </div>
  );
}
