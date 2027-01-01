import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { outagesItem } from 'app/outages/menuItem';
import { RenewablesOutages } from './RenewablesOutages';

export const menu: FunctionMenu = {
  id: 'renewables/outages',
  folder: 'component/renewables/outages',
  order: 20,
  label: 'Outages',
  hint: 'Maintenance of wind and solar plants and its dates',
  icon: lineIcon(<path d="M12.5 4a4 4 0 0 0-4.6 5.4L4 13.3 6.7 16l3.9-3.9A4 4 0 0 0 16 7.5l-2.4 1.6-2-2Z" />),
  items: [
    outagesItem('renewablesOutages', 'Maintenance of wind and solar', RenewablesOutages),
  ],
};
