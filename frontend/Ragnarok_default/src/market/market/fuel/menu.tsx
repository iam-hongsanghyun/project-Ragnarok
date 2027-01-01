import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { FuelContractsSection } from './sections/FuelContracts';

export const menu: FunctionMenu = {
  id: 'market/fuel',
  folder: 'market/market/fuel',
  order: 10,
  label: 'Fuel',
  hint: 'Fuel contracts: price, amounts and what must be taken',
  icon: lineIcon(<path d="M10 3.5c3 3.5 4.5 5.5 4.5 8a4.5 4.5 0 0 1-9 0c0-2.5 1.5-4.5 4.5-8Z" />),
  items: [
    { id: 'fuelContracts', label: 'Fuel contracts', render: (p) => <FuelContractsSection model={p.model} onSessionSync={p.onSessionSync} onSessionReload={p.onSessionReload} /> },
  ],
};
