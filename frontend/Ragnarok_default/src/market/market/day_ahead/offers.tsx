/** What this function offers to the others (docs/screen-register.md). */
import React from 'react';
import { Missing, type ResultCard } from 'app/runs/resultCards';
import { DayAheadCard } from './cards/DayAheadCard';

export const resultCards: readonly ResultCard[] = [
  {
    kind: 'day-ahead',
    title: 'Day-ahead and real time',
    places: { run: { order: 200, shows: (r) => !!r.dayAhead } },
    render: (p) => (
      p.results.dayAhead
      ? <DayAheadCard data={p.results.dayAhead} currencySymbol={p.currencySymbol} />
      : <Missing>This run had no separate day-ahead and real-time stages.</Missing>
    ),
  },
];

export { runBlocks } from './logic/settings';
