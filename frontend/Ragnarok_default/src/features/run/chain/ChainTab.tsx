/**
 * The Chain tab: one place for the stages LT, PASA, MT and ST, with a switch between two calculations that know nothing of each other.
 * Optimisation is the chain of solves; simulation is the market in which companies decide by rules. Without the market module there is
 * no switch and the tab is the chain alone.
 */
import React from 'react';
import { usePersistedState } from 'shared/hooks/usePersistedState';
import { MODE_KEY, type ChainMode } from './mode';

type Show = (modeSwitch: React.ReactNode) => React.ReactElement;

const MODES: { mode: ChainMode; label: string; title: string }[] = [
  { mode: 'optimisation', label: 'Optimisation', title: 'One least-cost plan: each stage is a solve of the whole system' },
  { mode: 'simulation', label: 'Simulation', title: 'Each company decides by its own rules; the solver only dispatches' },
];

export function ChainTab({ optimisation, simulation }: { optimisation: Show; simulation: Show | false }) {
  const [mode, setMode] = usePersistedState<ChainMode>(MODE_KEY, 'optimisation');
  if (!simulation) return optimisation(null);
  const modeSwitch = (
    <span className="chain-mode" role="radiogroup" aria-label="Optimisation or simulation">
      {MODES.map((m) => (
        <button key={m.mode} type="button" role="radio" aria-checked={mode === m.mode} title={m.title}
          className={`ghost-button sm${mode === m.mode ? ' is-on' : ''}`} onClick={() => setMode(m.mode)}>{m.label}</button>
      ))}
    </span>
  );
  return mode === 'simulation' ? simulation(modeSwitch) : optimisation(modeSwitch);
}
