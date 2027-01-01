import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { EvFleetsSection } from './sections/EvFleets';
import { forgeTool } from 'app/shell/tabs/forgeTool';

export const menu: FunctionMenu = {
  id: 'demand/ev',
  folder: 'component/demand/ev',
  order: 30,
  label: 'EV',
  hint: 'Fleets of electric vehicles and their charging',
  icon: lineIcon(<path d="M3.5 12.5V9.5l2-4h7l2.5 4 1.5.5v2.5ZM6.5 14.5v-2M13.5 14.5v-2M3.5 9.5h11" />),
  items: [
    { id: 'evFleets', label: 'EV fleets', render: (p) => <EvFleetsSection model={p.model} onSessionSync={p.onSessionSync} onSessionReload={p.onSessionReload} /> },
    forgeTool('evDemand'),
  ],
};
