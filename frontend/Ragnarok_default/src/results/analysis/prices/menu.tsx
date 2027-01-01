import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { LmpDecompositionSection } from './sections/LmpDecomposition';

export const menu: FunctionMenu = {
  id: 'analysis/prices',
  folder: 'results/analysis/prices',
  order: 20,
  label: 'Prices',
  hint: 'What a price at a bus is made of',
  icon: lineIcon(<path d="M4 4h6l6.5 6.5-6 6L4 10ZM7 7v.1" />),
  items: [
    { id: 'lmpDecomposition', label: 'LMP decomposition', withNextRun: true, render: (p) => <LmpDecompositionSection {...p} /> },
  ],
};
