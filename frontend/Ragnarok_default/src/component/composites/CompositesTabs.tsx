/** Draws the composite builder of the open tab: every composite, or those of one part. Nothing on any other tab. */
import React from 'react';
import { GenerationPlantsView } from 'component/generation/plants/GenerationPlantsView';
import { StoragePlantsView } from 'component/storage/plants/StoragePlantsView';
import { P2XPlantsView } from 'component/demand/p2x/P2XPlantsView';
import type { CompositesHostProps } from 'app/composites/CompositesView';
import { COMPOSITES_TABS, type CompositesTab } from 'app/composites/menuItem';
import { AllCompositesView } from './AllCompositesView';

const VIEWS: Record<CompositesTab, React.ComponentType<CompositesHostProps>> = {
  Composites: AllCompositesView,
  'generation/plants/composites': GenerationPlantsView,
  'storage/plants/composites': StoragePlantsView,
  'demand/p2x/composites': P2XPlantsView,
};

export function CompositesTabs({ tab, ...host }: CompositesHostProps & { tab: string }) {
  const View = COMPOSITES_TABS.some((t) => t === tab) ? VIEWS[tab as CompositesTab] : null;
  return View && <View {...host} />;
}
