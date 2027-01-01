import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { outagesItem } from 'app/outages/menuItem';
import { GenerationOutages } from './GenerationOutages';
import { MaintenanceSection } from './sections/Maintenance';

export const menu: FunctionMenu = {
  id: 'generation/outages',
  folder: 'component/generation/outages',
  order: 20,
  label: 'Outages',
  hint: 'Outage rates, maintenance and its dates of power plants; relax maintenance for a linear run',
  icon: lineIcon(<path d="M12.5 4a4 4 0 0 0-4.6 5.4L4 13.3 6.7 16l3.9-3.9A4 4 0 0 0 16 7.5l-2.4 1.6-2-2Z" />),
  items: [
    outagesItem('generationOutages', 'Outages and maintenance', GenerationOutages),
    { id: 'relaxMaintenance', label: 'Relax maintenance', render: (p) => <MaintenanceSection {...p} /> },
  ],
};
