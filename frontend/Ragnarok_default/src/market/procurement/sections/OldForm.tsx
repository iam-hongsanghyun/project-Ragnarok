/** Offers the contracts of a form that is no longer there as rows, once: taken or not, its settings are gone after that. */
import React from 'react';
import { usePlace } from 'app/place/place';
import { saveRows, saveSeries } from '../api';
import { forgetOldForm, oldForm } from '../logic/oldForm';
import { cellsOf, draftOf, NAME_OF, SHEETS, type TableId } from '../logic/tables';
import { useJob, type TableProps } from '../useTable';

export function OldForm({ model, onSessionSync, onSessionReload }: TableProps) {
  const [gone, setGone] = React.useState(false);
  const job = useJob();
  const { inCase, sessionId } = usePlace();
  const taken = Object.fromEntries((Object.keys(SHEETS) as TableId[]).map((t) => [t, (model[SHEETS[t]] ?? []).map((r) => String(r[NAME_OF[t]] ?? ''))]));
  const found = gone || inCase ? null : oldForm(taken);
  if (!found) return job.message ? <p className="sg-setting-hint" role="status">{job.message}</p> : null;
  const tables = Object.entries(found.rows) as [TableId, NonNullable<(typeof found.rows)[TableId]>][];
  const take = () => job.run(async () => {
    await onSessionSync?.();
    const kept = found.prices.length > 0 && found.prices.length === (model.snapshots ?? []).length;
    if (kept) await saveSeries('Earlier prices', found.prices, sessionId);
    for (const [table, rows] of tables) await saveRows(table, [...cellsOf(draftOf(model[SHEETS[table]])), ...rows], sessionId);
    forgetOldForm();
    await onSessionReload?.();
    setGone(true);
    return `Added to the tables.${found.prices.length > 0 && !kept ? ` The ${found.prices.length} typed prices were not kept: the model has ${(model.snapshots ?? []).length} snapshots.` : ''}`;
  });
  return (
    <div className="result-table-card" data-tour="procurement-old-form">
      <h4>From an earlier version of this project</h4>
      <p>The form Hedging mix is now part of Procurement. This is what it held. Add it to the tables, or leave it; then it is not shown again.</p>
      {tables.map(([table, rows]) => (
        <ul key={table} aria-label={SHEETS[table]}>
          {rows.map((r, i) => <li key={i}><strong>{String(r[NAME_OF[table]])}</strong> ({NAME_OF[table]}): {Object.entries(r).filter(([k]) => k !== NAME_OF[table]).map(([k, v]) => `${k} ${v}`).join('; ')}</li>)}
        </ul>
      ))}
      <ul aria-label="What to know">{found.said.map((s) => <li key={s}>{s}</li>)}</ul>
      {found.prices.length > 0 && <details><summary>The {found.prices.length} typed prices</summary><p>{found.prices.join(', ')}</p></details>}
      <div className="forge-actions">
        <button type="button" className="run-button" disabled={job.busy} onClick={() => void take()}>{job.busy ? 'Adding...' : 'Add to the tables'}</button>
        <button type="button" className="tb-btn tb-btn--muted" disabled={job.busy} onClick={() => { forgetOldForm(); setGone(true); }}>Leave it</button>
      </div>
      {job.error && <p className="sg-setting-hint" role="alert">{job.error}</p>}
    </div>
  );
}
