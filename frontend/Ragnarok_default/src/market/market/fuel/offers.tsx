/** What this function offers to the others (docs/screen-register.md). */
import React from 'react';
import { Missing, type ResultCard } from 'app/runs/resultCards';
import { FuelContractsCard } from './cards/FuelContractsCard';

export { FuelCostsPreviewPanel } from './FuelCostsPreviewPanel';

export const resultCards: readonly ResultCard[] = [
  {
    kind: 'fuelContracts',
    title: 'Fuel contracts and take-or-pay',
    places: { run: { order: 180, shows: (r) => !!r.fuelContracts } },
    render: (p) => (
      p.results.fuelContracts
      ? <FuelContractsCard data={p.results.fuelContracts} currencySymbol={p.currencySymbol} />
      : <Missing>This run has no fuel contracts (Market &amp; Policy, Fuel contracts).</Missing>
    ),
  },
];
