/** What this function offers to the others (docs/screen-register.md). */
import React from 'react';
import { Missing, type ResultCard } from 'app/runs/resultCards';
import { ProcurementCard } from './cards/ProcurementCard';

export const resultCards: readonly ResultCard[] = [
  {
    kind: 'procurement',
    title: 'Procurement of the site',
    places: { run: { order: 170, shows: (r) => !!r.procurement } },
    render: (p) => (
      p.results.procurement
      ? <ProcurementCard data={p.results.procurement} currencySymbol={p.currencySymbol} />
      : <Missing>This run did not solve a site (Market, Procurement).</Missing>
    ),
  },
];

export { runBlocks } from './logic/settings';
