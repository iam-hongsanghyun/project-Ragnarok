/** Control-panel tab-module — switch constraints such as ramp limits off for a filtered set of components, values kept. */
import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { TabModuleDefinition } from 'app/shell/tabs/types';

export const controlPanelModule: TabModuleDefinition = {
  id: 'ControlPanel',
  label: 'Control Panel',
  hint: 'Switch constraints on and off by carrier or any column, values kept',
  // Two slider switches.
  icon: lineIcon(<>
    <rect x="3" y="4.5" width="14" height="4" rx="2" />
    <circle cx="13" cy="6.5" r="1.4" />
    <rect x="3" y="11.5" width="14" height="4" rx="2" />
    <circle cx="7" cy="13.5" r="1.4" />
  </>),
  area: 'setup',
  order: 45,
};
