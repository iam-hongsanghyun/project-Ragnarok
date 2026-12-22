/** Chain tab-module — the yearly plans a rolling run follows, and how closely it follows them. */
import React from 'react';
import { lineIcon } from 'shared/components/lineIcon';
import type { TabModuleDefinition } from 'shell/tabs/types';

export const chainModule: TabModuleDefinition = {
  id: 'Chain',
  label: 'Chain',
  hint: 'Plans that a rolling run follows for yearly limits and storage levels',
  description:
    'A rolling run solves one window at a time and cannot see the rest of the year. Here you give it a plan: how much of a '
    + 'yearly limit may be used by each date, or the level a storage should hold, with a price. The method and the price band '
    + 'set how closely the run follows it. Saved in the project.',
  // Two linked rings.
  icon: lineIcon(<>
    <rect x="2.5" y="7" width="8.5" height="6" rx="3" />
    <rect x="9" y="7" width="8.5" height="6" rx="3" />
  </>),
  area: 'setup',
  order: 46,
};
