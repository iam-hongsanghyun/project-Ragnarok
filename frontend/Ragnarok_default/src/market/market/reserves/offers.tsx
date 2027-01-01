/** What this function offers to the others (docs/screen-register.md). */
import React from 'react';
import { Missing, type ResultCard } from 'app/runs/resultCards';
import { ReserveCard } from './cards/ReserveCard';

export const resultCards: readonly ResultCard[] = [
  {
    kind: 'reserve',
    title: 'Operating reserve (price & headroom)',
    places: { run: { order: 230, shows: (r) => !!r.reserve?.enabled }, market: { order: 60, shows: (r) => !!r.reserve?.enabled } },
    render: (p) => (
      p.results.reserve?.enabled
      ? <ReserveCard data={p.results.reserve} currencySymbol={p.currencySymbol} />
      : <Missing>This run did not co-optimize operating reserve.</Missing>
    ),
  },
];

export { runBlocks } from './logic/settings';
