/** Physical Risk tab-module — climate exposure of the asset fleet. */
import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { TabModuleDefinition } from 'app/shell/tabs/types';

export const physicalRiskModule: TabModuleDefinition = {
  id: 'PhysicalRisk',
  label: 'Physical Risk',
  hint: 'Climate exposure & physical risk',
  // A hazard triangle (climate exposure / physical risk).
  icon: lineIcon(<>
    <path d="M10 3.5 17 16H3Z" />
    <path d="M10 8v4" />
    <circle cx="10" cy="14.2" r="0.6" fill="currentColor" stroke="none" />
  </>),
  area: 'risk',
  order: 70,
};
