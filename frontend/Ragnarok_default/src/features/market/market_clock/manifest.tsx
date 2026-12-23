/** Actor-market tab-module: companies decide by year, month and day; off until the user turns it on. */
import React from 'react';
import { lineIcon } from 'shared/components/lineIcon';
import type { TabModuleDefinition } from 'shell/tabs/types';

export const marketSimModule: TabModuleDefinition = {
  id: 'MarketSim',
  label: 'Actor market',
  hint: 'Companies decide by year, month and day; prices, payments and statements follow',
  description:
    'Simulates a market in which each company decides on its own: plants to build and retire by year, outages by month, offers and '
    + 'use of electricity by day. Every decision has a reason, every payment a payer and a receiver. Off until you turn it on.',
  // A clock.
  icon: lineIcon(<>
    <circle cx="10" cy="10" r="7" />
    <path d="M10 6v4l3 2" />
  </>),
  area: 'setup',
  order: 48,
  defaultOff: true,
};
