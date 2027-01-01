/** What this function offers to the others (docs/screen-register.md). */
import React from 'react';
import { Missing, type ResultCard } from 'app/runs/resultCards';
import { EvFleetsCard } from './cards/EvFleetsCard';

export const resultCards: readonly ResultCard[] = [
  {
    kind: 'ev-fleets',
    title: 'EV fleets (charging and vehicle-to-grid)',
    places: { run: { order: 490, shows: (r) => !!r.evFleets && r.evFleets.fleets.length > 0 } },
    render: (p) => (
      p.results.evFleets
      ? <EvFleetsCard data={p.results.evFleets} />
      : <Missing>This run did not include an EV fleet.</Missing>
    ),
  },
];
