import type { ViewItem } from 'app/shell/tabs/types';

/** The tabs of the composite builder. The first one shows every composite and is the id of old links; the others show the plants of their part. */
export const COMPOSITES_TABS = ['Composites', 'generation/plants/composites', 'storage/plants/composites', 'demand/p2x/composites'] as const;
export type CompositesTab = typeof COMPOSITES_TABS[number];

export const compositesItem = (tab: CompositesTab): ViewItem => ({ id: tab, label: 'Composites', tab });
