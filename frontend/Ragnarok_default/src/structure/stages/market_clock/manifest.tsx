/** Actor-market tab-module: companies decide by year, month and day. */
import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { TabModuleDefinition } from 'app/shell/tabs/types';

export const marketSimModule: TabModuleDefinition = {
  id: 'MarketSim',
  label: 'Actor market',
  hint: 'Companies decide by year, month and day; prices, payments and statements follow',
  // A clock.
  icon: lineIcon(<>
    <circle cx="10" cy="10" r="7" />
    <path d="M10 6v4l3 2" />
  </>),
  area: 'setup',
  order: 48,
};
