/** Composites tab-module — multi-component assets (BESS, CCGT / OCGT, gas + H2 co-firing, Power-to-X) and how they connect. */
import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { TabModuleDefinition } from 'app/shell/tabs/types';

export const compositesModule: TabModuleDefinition = {
  id: 'Composites',
  label: 'Composites',
  hint: 'Multi-component assets: BESS, CCGT/OCGT, gas+H2 co-firing, Power-to-X',
  // Two boxes joined by a line: components linked into one asset.
  icon: lineIcon(<>
    <rect x="2.5" y="6.5" width="5" height="7" rx="1" />
    <rect x="12.5" y="6.5" width="5" height="7" rx="1" />
    <path d="M7.5 10h5" />
  </>),
  area: 'model',
  order: 25,
};
