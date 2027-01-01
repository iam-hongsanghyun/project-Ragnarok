import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { outagesItem } from 'app/outages/menuItem';
import { NetworkOutages } from './NetworkOutages';

export const menu: FunctionMenu = {
  id: 'network/outages',
  folder: 'component/network/outages',
  order: 40,
  label: 'Outages',
  hint: 'Lines, transformers and links between electric buses, and what can be set for them',
  icon: lineIcon(<path d="M12.5 4a4 4 0 0 0-4.6 5.4L4 13.3 6.7 16l3.9-3.9A4 4 0 0 0 16 7.5l-2.4 1.6-2-2Z" />),
  items: [
    outagesItem('networkOutages', 'Outages of the network', NetworkOutages),
  ],
};
