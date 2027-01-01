/** What this function offers to the others (docs/screen-register.md). */
import React from 'react';
import { Missing, type ResultCard } from 'app/runs/resultCards';
import { PiecewiseCard } from './piecewise/cards/PiecewiseCard';

export const csvFolder = () => import('./logic/csvFolder');
export { fetchColumnStats } from './api';
export { TablesPane } from './grid/TablesPane';
export { CostCurvePanel } from './piecewise/CostCurvePanel';

export const resultCards: readonly ResultCard[] = [
  {
    kind: 'piecewise',
    title: 'Piecewise cost curves (solved)',
    places: { run: { order: 40, shows: (r) => !!r.piecewise } },
    render: (p) => (
      p.results.piecewise
      ? <PiecewiseCard data={p.results.piecewise} currencySymbol={p.currencySymbol} />
      : <Missing>No piecewise curves in this run (add a &lt;component&gt;-&lt;attribute&gt;-pw sheet in Forge).</Missing>
    ),
  },
];
