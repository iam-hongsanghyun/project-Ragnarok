import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { forgeTool } from 'app/shell/tabs/forgeTool';
import { SitingView } from './SitingView';
import { SETTINGS_DEFAULTS } from 'app/constants';

export const menu: FunctionMenu = {
  id: 'renewables/siting',
  folder: 'component/renewables/siting',
  order: 10,
  label: 'Siting',
  hint: 'Add a renewable potential as plants; screen sites; weather profiles',
  icon: lineIcon(<>
    <path d="M10 17s-5-4.6-5-8.2a5 5 0 0 1 10 0C15 12.4 10 17 10 17Z" />
    <circle cx="10" cy="8.6" r="1.8" />
  </>),
  items: [
    { id: 'Siting', label: 'Siting', tab: 'Siting', view: (app) => (
        <SitingView
          model={app.workingModel.model}
          bounds={app.facts.bounds}
          onSyncModel={app.workingModel.handleSessionSync}
          onModelChanged={app.modelLoad.refreshStaticFromSession}
          expansionResults={app.shownRun.displayResults?.expansionResults ?? null}
          currencySymbol={app.settings.currencySymbol}
          discountRate={app.settings.discountRate ?? SETTINGS_DEFAULTS.discountRate}
          runName={app.shownRun.activeRunName}
          period={app.shownRun.selectedPeriod}
        />
      ) },
    forgeTool('renewable'),
  ],
};
