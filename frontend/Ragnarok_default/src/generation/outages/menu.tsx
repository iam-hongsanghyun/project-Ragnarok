import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { MaintenanceSection } from './sections/Maintenance';

export const menu: FunctionMenu = {
  id: 'generation/outages',
  label: 'Outages',
  hint: 'Maintenance windows of generators, links and processes',
  icon: lineIcon(<path d="M12.5 4a4 4 0 0 0-4.6 5.4L4 13.3 6.7 16l3.9-3.9A4 4 0 0 0 16 7.5l-2.4 1.6-2-2Z" />),
  items: [
    { id: 'relaxMaintenance', label: 'Relax maintenance', render: (p) => <MaintenanceSection {...p} /> },
  ],
};
