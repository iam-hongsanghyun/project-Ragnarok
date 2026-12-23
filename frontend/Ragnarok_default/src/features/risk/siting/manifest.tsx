/** Siting tab-module — a renewable potential becomes plants, and sites are screened on their history. */
import React from 'react';
import { lineIcon } from 'shared/components/lineIcon';
import type { TabModuleDefinition } from 'shell/tabs/types';

export const sitingModule: TabModuleDefinition = {
  id: 'Siting',
  label: 'Siting',
  hint: 'Add a renewable potential as plants; screen sites',
  description:
    'Upload a renewable potential (points or areas with their greatest MW), share it among '
    + 'the buses, cut it into plants and add them: for expansion, as existing plants or as '
    + 'projects of the market simulation. Screening compares sites and regions on their history '
    + '(correlation, complementarity, portfolios). Nothing touches the model until you add it.',
  // A map pin (where to build).
  icon: lineIcon(<>
    <path d="M10 17s-5-4.6-5-8.2a5 5 0 0 1 10 0C15 12.4 10 17 10 17Z" />
    <circle cx="10" cy="8.6" r="1.8" />
  </>),
  area: 'risk',
  order: 80,
};
