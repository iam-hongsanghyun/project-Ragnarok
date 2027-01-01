import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { PhysicalRiskView } from './PhysicalRiskView';

export const menu: FunctionMenu = {
  id: 'analysis/climate_risk',
  folder: 'results/analysis/climate_risk',
  order: 60,
  label: 'Climate risk',
  hint: 'Climate exposure and physical risk of the plants',
  icon: lineIcon(<>
    <path d="M10 3.5 17 16H3Z" />
    <path d="M10 8v4" />
    <circle cx="10" cy="14.2" r="0.6" fill="currentColor" stroke="none" />
  </>),
  items: [
    { id: 'PhysicalRisk', label: 'Physical Risk', tab: 'PhysicalRisk', view: (app) => (
        <PhysicalRiskView
          currencySymbol={app.settings.currencySymbol}
        />
      ) },
  ],
};
