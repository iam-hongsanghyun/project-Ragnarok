/** What this function offers to the others (docs/screen-register.md). */
import React from 'react';
import type { ResultCard } from 'app/runs/resultCards';
import { AnnualBudgetsCard } from './annual_budgets/cards/AnnualBudgetsCard';

export const resultCards: readonly ResultCard[] = [
  {
    kind: 'annual-budgets',
    title: 'Annual budgets (budget, achieved, dual)',
    places: { run: { order: 320, shows: (r) => (r.annualBudgets?.length ?? 0) > 0, height: () => ({ height: 200 }) } },
    render: (p) => <AnnualBudgetsCard runName={p.runName} />,
  },
];
