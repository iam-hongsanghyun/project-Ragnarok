/** One choice per stage: off, optimise or simulate, in any combination. It knows nothing of the card it stands in. */
import React from 'react';
import { STAGES, WAYS, wayOf, type Stage, type StageWays, type Way } from 'app/market_cards/api';

const LABEL: Record<Way, string> = { off: 'Off', optimise: 'Optimise', simulate: 'Simulate' };
/** What a stage does in the way that is chosen. */
const DOES: Record<Stage, Record<Way, string>> = {
  LT: {
    off: 'Years. Nobody builds or retires, and what is due comes into service or retires on its date.',
    optimise: 'Years. What to build and retire is solved for the least cost of the whole system; WACC, needed price and loans are worked out for it.',
    simulate: 'Years. Companies decide what to build and retire; WACC, needed price and loans.',
  },
  PASA: {
    off: 'Whether load can be served. Nothing is checked, and no operator is asked.',
    optimise: 'Places the maintenance of the year (units with maintainable on) for the least shortage, and shows what is still short.',
    simulate: 'Whether load can be served, by region and month.',
  },
  MT: {
    off: 'Months. The outages are those in RAGNAROK_MaintenanceSchedule and those an optimised PASA places.',
    optimise: 'Months. Plans storage and the limits over a longer time (budgets, emissions), and the days follow the plan.',
    simulate: 'Months. Companies decide outages and the use of each month.',
  },
  ST: {
    off: 'Days. No prices and no income of a company.',
    optimise: 'Days. Least-cost dispatch with the grid, without offers; prices and payments.',
    simulate: 'Days. Offers, dispatch, prices and payments.',
  },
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
          <span className="msim-note">{DOES[s][wayOf(stages, s)]}</span>
        </label>
      ))}
    </div>
  );
}
