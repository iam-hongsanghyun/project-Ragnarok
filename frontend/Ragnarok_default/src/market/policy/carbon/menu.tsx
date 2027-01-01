import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { CarbonSection } from './carbon_pricing/sections/Carbon';
import { PollutantsSection } from './emissions/sections/Pollutants';

export const menu: FunctionMenu = {
  id: 'policy/carbon',
  folder: 'market/policy/carbon',
  order: 10,
  label: 'Carbon',
  hint: 'Carbon price and its schedule; SOx, NOx and dust',
  hintWithoutExperimental: 'Carbon price and its schedule',
  icon: lineIcon(<path d="M6 14a3 3 0 0 1 0-6 4 4 0 0 1 7.7-1A3.5 3.5 0 0 1 14 14Z" />),
  items: [
    { id: 'carbon', label: 'Carbon price', render: (p) => <CarbonSection {...p} /> },
    { id: 'pollutants', label: 'SOx, NOx and dust', render: (p) => <PollutantsSection model={p.model} onSessionSync={p.onSessionSync} onSessionReload={p.onSessionReload} /> },
  ],
};
