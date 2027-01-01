import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { CapacityMarketSection } from './sections/CapacityMarket';

export const menu: FunctionMenu = {
  id: 'market/capacity',
  folder: 'market/market/capacity',
  order: 50,
  label: 'Capacity',
  hint: 'Capacity market: who is paid to be there',
  icon: lineIcon(<path d="M4 16V11h3v5M8.5 16V7h3v9M13 16V4h3v12M3 16h14" />),
  items: [
    { id: 'capacityMarket', label: 'Capacity market', render: (p) => <CapacityMarketSection {...p} /> },
  ],
};
