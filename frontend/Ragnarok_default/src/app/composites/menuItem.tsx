import React from 'react';
import { SETTINGS_DEFAULTS } from 'app/constants';
import type { ViewItem } from 'app/shell/tabs/types';
import { CompositesTabs } from './CompositesTabs';

/** The tabs of the composite builder. The first one shows every composite and is the id of old links; the others show the plants of their part. */
export const COMPOSITES_TABS = ['Composites', 'generation/plants/composites', 'storage/plants/composites', 'demand/p2x/composites'] as const;
export type CompositesTab = typeof COMPOSITES_TABS[number];

export const compositesItem = (tab: CompositesTab): ViewItem => ({
  id: tab,
  label: 'Composites',
  tab,
  view: ({ composites, settings, workingModel }) => (
    <CompositesTabs
      tab={tab}
      model={workingModel.model}
      discountRate={settings.discountRate ?? SETTINGS_DEFAULTS.discountRate}
      currencySymbol={settings.currencySymbol}
      onApplyPlantChange={composites.handleApplyPlantChange}
      focusPlantId={composites.compositeFocus}
      onFocusHandled={() => composites.setCompositeFocus(null)}
      focusBus={composites.compositeBus}
      onBusHandled={() => composites.setCompositeBus(null)}
    />
  ),
});
