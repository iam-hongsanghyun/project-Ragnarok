/** What this function offers to the others (docs/screen-register.md). */
import React from 'react';
import { Missing, type ResultCard } from 'app/runs/resultCards';
import { LmpDecompositionCard } from './cards/LmpDecompositionCard';
import { PriceFormationCard } from './cards/PriceFormationCard';

export const resultCards: readonly ResultCard[] = [
  {
    kind: 'price-formation',
    title: 'Price formation (why the price is what it is)',
    places: { run: { order: 130, shows: (r) => !!r.priceFormation && r.priceFormation.series.length > 0 } },
    render: (p) => (
      p.results.priceFormation
      ? <PriceFormationCard data={p.results.priceFormation} />
      : <Missing>No price-formation data for this run (needs an LP run with prices).</Missing>
    ),
  },
  {
    kind: 'lmp-decomposition',
    title: 'LMP decomposition (energy vs congestion)',
    places: { run: { order: 290, shows: (r) => !!r.lmpDecomposition?.enabled } },
    render: (p) => (
      p.results.lmpDecomposition?.enabled
      ? <LmpDecompositionCard data={p.results.lmpDecomposition} />
      : <Missing>LMP decomposition was not enabled for this run.</Missing>
    ),
  },
];

export { runBlocks } from './logic/settings';
