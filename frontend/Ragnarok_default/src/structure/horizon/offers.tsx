/** What this function offers to the others (docs/screen-register.md). */
import React from 'react';
import { Missing, type ResultCard } from 'app/runs/resultCards';
import { NearOptimalCard } from './cards/NearOptimalCard';
import { StochasticScenariosCard } from './stochastic/cards/StochasticScenariosCard';

export const resultCards: readonly ResultCard[] = [
  {
    kind: 'near-optimal',
    title: 'Near-optimal capacity corridor (MGA)',
    places: { run: { order: 380, shows: (r) => !!r.nearOptimal && r.nearOptimal.alternatives.length > 0 } },
    render: (p) => (
      p.results.nearOptimal
      ? <NearOptimalCard data={p.results.nearOptimal} />
      : <Missing>This run did not include MGA near-optimal exploration.</Missing>
    ),
  },
  {
    kind: 'stochastic-scenarios',
    title: 'Stochastic scenarios',
    totals: true,
    places: { run: { order: 560, shows: (r) => !!r.stochastic?.enabled } },
    render: (p) => (
      p.results.stochastic?.enabled
      ? <StochasticScenariosCard stochastic={p.results.stochastic} currencySymbol={p.currencySymbol} expected={p.totals?.stochastic ?? null} />
      : <Missing>Stochastic mode not enabled.</Missing>
    ),
  },
];

export { runBlocks } from './logic/settings';
