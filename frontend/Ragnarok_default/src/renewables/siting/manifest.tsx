/** Siting tab-module — a renewable potential becomes plants, and sites are screened on their history. */
import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { TabModuleDefinition } from 'app/shell/tabs/types';

export const sitingModule: TabModuleDefinition = {
  id: 'Siting',
  label: 'Siting',
  hint: 'Add a renewable potential as plants; screen sites',
  // A map pin (where to build).
  icon: lineIcon(<>
    <path d="M10 17s-5-4.6-5-8.2a5 5 0 0 1 10 0C15 12.4 10 17 10 17Z" />
    <circle cx="10" cy="8.6" r="1.8" />
  </>),
  area: 'risk',
  order: 80,
};
