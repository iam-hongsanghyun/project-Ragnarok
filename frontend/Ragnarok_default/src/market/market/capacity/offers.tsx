/** What this function offers to the others (docs/screen-register.md). */
import React from 'react';
import { Missing, type ResultCard } from 'app/runs/resultCards';
import { CapacityMarketCard } from './cards/CapacityMarketCard';

export const resultCards: readonly ResultCard[] = [
  {
    kind: 'capacity-market',
    title: 'Capacity market',
    places: { run: { order: 220, shows: (r) => !!r.capacityMarket } },
    render: (p) => (
      p.results.capacityMarket
      ? <CapacityMarketCard data={p.results.capacityMarket} currencySymbol={p.currencySymbol} />
      : <Missing>This run had no capacity market.</Missing>
    ),
  },
];

export { runBlocks } from './logic/settings';
