/** What this function offers to the others (docs/screen-register.md). */
import React from 'react';
import { Missing, type ResultCard } from 'app/runs/resultCards';
import { ContingencyCard } from './cards/ContingencyCard';
import { PhaseShiftersCard } from './cards/PhaseShiftersCard';
import { PowerFlowCard } from './cards/PowerFlowCard';

export const resultCards: readonly ResultCard[] = [
  {
    kind: 'phase-shifters',
    title: 'Phase shifters (optimised angles)',
    addable: { label: 'Phase shifters', order: 80 },
    places: { run: { order: 60, shows: (r) => !!r.phaseShifters && r.phaseShifters.transformers.length > 0 } },
    render: (p) => (
      p.results.phaseShifters
      ? <PhaseShiftersCard data={p.results.phaseShifters} instanceId={p.card.id} />
      : <Missing>No optimised phase shifters in this run (set <code>phase_shift_min</code> &lt; <code>phase_shift_max</code> on a transformer).</Missing>
    ),
  },
  {
    kind: 'power-flow',
    title: 'Power flow (convergence & voltages)',
    places: { network: { order: 20, shows: (r) => !!r.powerFlow } },
    render: (p) => (
      p.results.powerFlow
      ? <PowerFlowCard data={p.results.powerFlow} />
      : <Missing>This run was not a power-flow study.</Missing>
    ),
  },
  {
    kind: 'contingency',
    title: 'N-1 contingency (security)',
    places: { network: { order: 20, shows: (r) => !r.powerFlow && !!r.contingency } },
    render: (p) => (
      p.results.contingency
      ? <ContingencyCard data={p.results.contingency} />
      : <Missing>This run was not an N-1 contingency analysis.</Missing>
    ),
  },
];

export { runBlocks } from './logic/settings';
