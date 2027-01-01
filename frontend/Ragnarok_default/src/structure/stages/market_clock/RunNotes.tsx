/** What the check of the inputs found, and what a run remarked. */
import React from 'react';
import { STAGES, type MarketRunDetail } from 'app/market_cards/api';
import { type InputCheck } from './api';

/** The steps that are no stage. */
const STEP: Record<string, string> = { OPEN: 'Begin of', END: 'End of' };

export function CheckResult({ checked }: { checked: InputCheck }) {
  const { steps, tables } = checked;
  return (
    <div role="status">
      {checked.ok
        ? <p className="msim-note">The inputs are complete.</p>
        : <><p className="msim-error">{checked.problems.length} problem(s) stop a run:</p><ul className="msim-list">{checked.problems.map((p) => <li key={p}>{p}</li>)}</ul></>}
      {checked.notes.length > 0 && <ul className="msim-list msim-note">{checked.notes.map((n) => <li key={n}>{n}</li>)}</ul>}
      {steps && (
        <p className="msim-note">
          Steps: {STAGES.filter((s) => steps[s]).map((s) => `${s} ${steps[s]}`).join(', ')}{(checked.runs ?? 1) > 1 ? `, in each of ${checked.runs} runs` : ''}. One round is {steps.period.every} {steps.period.unit}.
        </p>
      )}
      {Object.keys(tables).length > 0 && <p className="msim-note">{Object.entries(tables).map(([name, rows]) => `${name} ${rows}`).join(', ')} rows.</p>}
    </div>
  );
}

/** The error of a run, and each different remark once with the steps it was made in. */
export function Remarks({ detail }: { detail: MarketRunDetail }) {
  const remarks = React.useMemo(() => {
    const found = new Map<string, string[]>();
    for (const s of detail.log) for (const n of s.notes) found.set(n, [...(found.get(n) ?? []), `${STEP[s.stage] ?? s.stage} ${STEP[s.stage] ? s.year : s.start.slice(0, 10)}`]);
    return Array.from(found);
  }, [detail.log]);
  if (!detail.error && remarks.length === 0) return null;
  return (
    <section className="msim-section" aria-label="Remarks">
      <h4>Remarks: {detail.title || detail.run}</h4>
      {detail.error && <p className="msim-error" role="alert">{detail.error}</p>}
      <ul className="msim-list msim-note">
        {remarks.map(([note, where]) => <li key={note}>{note} ({where[0]}{where.length > 1 ? ` and ${where.length - 1} more step(s)` : ''})</li>)}
      </ul>
    </section>
  );
}
