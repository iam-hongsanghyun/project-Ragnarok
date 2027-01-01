/** What this function offers to the others (docs/screen-register.md). */
import React from 'react';
import { Missing, type ResultCard } from 'app/runs/resultCards';
import { PpaCard } from './cards/PpaCard';

export const resultCards: readonly ResultCard[] = [
  {
    kind: 'ppa',
    title: 'PPA contract (CfD settlement)',
    places: { run: { order: 440, shows: (r) => !!r.ppa && r.ppa.energyMWh > 0 } },
    render: (p) => (
      p.results.ppa
      ? <PpaCard data={p.results.ppa} />
      : <Missing>This run did not include a PPA valuation.</Missing>
    ),
  },
];

export { runBlocks } from './logic/settings';
