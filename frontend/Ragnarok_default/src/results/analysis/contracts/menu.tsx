import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { PpaSection } from './sections/Ppa';
import { ProcurementSection } from './procurement/sections/Procurement';

export const menu: FunctionMenu = {
  id: 'analysis/contracts',
  folder: 'results/analysis/contracts',
  label: 'Contracts',
  hint: 'Value of a PPA, and a strategy to buy power',
  icon: lineIcon(<path d="M5.5 3h9v14h-9ZM8 14v-3M10 14V8M12 14v-4.5" />),
  items: [
    { id: 'ppa', label: 'PPA contract', withNextRun: true, render: (p) => <PpaSection {...p} /> },
    { id: 'procurement', label: 'Procurement strategy', render: (p) => <ProcurementSection priceSeries={p.priceSeries ?? null} loadShape={p.loadShape ?? null} snapshotHours={p.snapshotHours ?? null} currency={p.currencySymbol} /> },
  ],
};
