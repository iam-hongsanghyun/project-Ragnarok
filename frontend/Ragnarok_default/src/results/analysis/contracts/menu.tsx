import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { PpaSection } from './sections/Ppa';

export const menu: FunctionMenu = {
  id: 'analysis/contracts',
  folder: 'results/analysis/contracts',
  order: 50,
  label: 'Contracts',
  hint: 'Value of a PPA against the prices of a run',
  icon: lineIcon(<path d="M5.5 3h9v14h-9ZM8 14v-3M10 14V8M12 14v-4.5" />),
  items: [
    { id: 'ppa', label: 'PPA contract', withNextRun: true, render: (p) => <PpaSection {...p} /> },
  ],
};
