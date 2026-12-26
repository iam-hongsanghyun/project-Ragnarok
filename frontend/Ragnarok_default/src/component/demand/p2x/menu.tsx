import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { registerP2XTechnologies } from 'app/composites/api';
import { compositesItem } from 'app/composites/menuItem';
import { fetchTechnologies } from './api';

registerP2XTechnologies(fetchTechnologies);

export const menu: FunctionMenu = {
  id: 'demand/p2x',
  folder: 'component/demand/p2x',
  label: 'Power-to-X',
  hint: 'Hydrogen, ammonia, methanol and e-fuel plants, and the RFNBO rules',
  icon: lineIcon(<path d="M8 3.5h4M9 3.5v5L4.5 16h11L11 8.5v-5M6.5 13h7" />),
  items: [
    compositesItem('demand/p2x/composites'),
  ],
};
