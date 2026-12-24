/** Chain tab-module — the yearly plans a rolling run follows, and how closely it follows them. */
import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { TabModuleDefinition } from 'app/shell/tabs/types';

export const chainModule: TabModuleDefinition = {
  id: 'Chain',
  label: 'Chain',
  hint: 'Plans that a rolling run follows for yearly limits and storage levels',
  // Two linked rings.
  icon: lineIcon(<>
    <rect x="2.5" y="7" width="8.5" height="6" rx="3" />
    <rect x="9" y="7" width="8.5" height="6" rx="3" />
  </>),
  area: 'setup',
  order: 46,
};
