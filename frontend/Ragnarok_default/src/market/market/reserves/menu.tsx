import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { ReserveSection } from './sections/Reserve';

export const menu: FunctionMenu = {
  id: 'market/reserves',
  folder: 'market/market/reserves',
  order: 40,
  label: 'Reserves',
  hint: 'Operating reserve: products and regions',
  icon: lineIcon(<path d="M4 6h12v9H4ZM7 6V4h6v2M7 10.5h6M10 8v5" />),
  items: [
    { id: 'reserve', label: 'Operating reserve', render: (p) => <ReserveSection {...p} /> },
  ],
};
