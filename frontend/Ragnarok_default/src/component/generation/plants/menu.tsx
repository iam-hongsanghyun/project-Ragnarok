import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { compositesItem } from 'app/composites/menuItem';
import { RampSection } from './sections/Ramp';
import { CofiringSection } from './sections/Cofiring';

export const menu: FunctionMenu = {
  id: 'generation/plants',
  folder: 'component/generation/plants',
  order: 10,
  label: 'Plants',
  hint: 'CCGT, OCGT and other composite plants, ramp limits, gas + H2 co-firing',
  icon: lineIcon(<path d="M3.5 16V9l4 2.5V9l4 2.5V4h3l1 12ZM3 16h14" />),
  items: [
    compositesItem('generation/plants/composites'),
    { id: 'ramp', label: 'Ramp-rate limits', render: (p) => <RampSection {...p} /> },
    { id: 'cofiring', label: 'Gas + H2 co-firing', render: (p) => <CofiringSection {...p} /> },
  ],
};
