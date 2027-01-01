/** Stored runs picked one after another, in the order they are picked. */
import React from 'react';
import type { ReportRunOption } from 'app/session/api/runs';

export function RunPicker({ label, runs, chosen, onChange }: { label: string; runs: ReportRunOption[]; chosen: string[]; onChange: (names: string[]) => void }) {
  const nameOf = (name: string) => runs.find((r) => r.name === name)?.label || name;
  const shown = (name: string) => (there.some((n) => n !== name && nameOf(n) === nameOf(name)) ? `${nameOf(name)} (${name})` : nameOf(name));
  const there = chosen.filter((n) => runs.some((r) => r.name === n));
  return (
    <span className="forge-actions">
      {there.map((n) => <button key={n} type="button" className="tb-btn" title={`Take ${n} out`} onClick={() => onChange(there.filter((c) => c !== n))}>{shown(n)} ×</button>)}
      <select className="sg-select" aria-label={label} value="" disabled={runs.length === 0} onChange={(e) => { if (e.target.value) onChange([...there, e.target.value]); }}>
        <option value="">{runs.length === 0 ? 'No stored runs' : `${label}...`}</option>
        {runs.filter((r) => !there.includes(r.name)).map((r) => <option key={r.name} value={r.name}>{r.label ? `${r.label} (${r.name})` : r.name}</option>)}
      </select>
    </span>
  );
}
