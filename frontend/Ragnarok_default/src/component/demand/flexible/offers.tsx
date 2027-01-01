/** What this function offers to the others (docs/screen-register.md). */
import React from 'react';
import { Missing, type ResultCard } from 'app/runs/resultCards';
import { DemandResponseCard } from './cards/DemandResponseCard';
import { FlexDemandCard } from './cards/FlexDemandCard';
import { PriceElasticCard } from './cards/PriceElasticCard';

export const resultCards: readonly ResultCard[] = [
  {
    kind: 'demand-response',
    title: 'Demand response (shiftable load)',
    places: { run: { order: 460, shows: (r) => !!r.demandResponse && r.demandResponse.loads.length > 0 } },
    render: (p) => (
      p.results.demandResponse
      ? <DemandResponseCard data={p.results.demandResponse} />
      : <Missing>This run did not include demand response.</Missing>
    ),
  },
  {
    kind: 'price-elastic',
    title: 'Price-elastic demand',
    places: { run: { order: 470, shows: (r) => !!r.priceElastic && r.priceElastic.loads.length > 0 } },
    render: (p) => (
      p.results.priceElastic
      ? <PriceElasticCard data={p.results.priceElastic} />
      : <Missing>This run did not include price-elastic demand.</Missing>
    ),
  },
  {
    kind: 'flex-demand',
    title: 'Flexible demand resources',
    places: { run: { order: 480, shows: (r) => !!r.flexDemand?.resources.length } },
    render: (p) => (
      p.results.flexDemand
      ? <FlexDemandCard data={p.results.flexDemand} currencySymbol={p.currencySymbol} />
      : <Missing>This run had no flexible demand resources.</Missing>
    ),
  },
];

export { runBlocks } from './logic/settings';
