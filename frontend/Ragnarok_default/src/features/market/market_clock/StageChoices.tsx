/** One choice per stage: off, optimise or simulate, in any combination. It knows nothing of the card it stands in. */
import React from 'react';
import { STAGES, WAYS, wayOf, type Stage, type StageWays, type Way } from './api';

const LABEL: Record<Way, string> = { off: 'Off', optimise: 'Optimise (not connected yet)', simulate: 'Simulate' };
const DOES: Record<Stage, string> = {
  LT: 'Years: who builds and retires what; WACC, needed price and loans. Off: nobody builds or retires, and what is due comes into service or retires on its date.',
  PASA: 'Whether load can be served, by region and month. Off: nothing is checked and no operator is asked.',
  MT: 'Months: outages and the use of each month. Off: the outages are those in RAGNAROK_MaintenanceSchedule.',
  ST: 'Days: offers, dispatch, prices and payments. Off: no prices and no income of a company.',
};

export function StageChoices({ stages, onChange }: { stages: StageWays | undefined; onChange: (stages: StageWays) => void }) {
  return (
    <div role="group" aria-label="Stages">
      {STAGES.map((s) => (
        <label key={s} className="msim-stage">
          <strong>{s}</strong>
          <select aria-label={s} value={wayOf(stages, s)} onChange={(e) => onChange({ ...stages, [s]: e.target.value as Way })}>
            {WAYS.map((w) => <option key={w} value={w}>{LABEL[w]}</option>)}
          </select>
          <span className="msim-note">{DOES[s]}</span>
        </label>
      ))}
    </div>
  );
}
