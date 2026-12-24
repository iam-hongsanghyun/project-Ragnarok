import type { ViewItem } from 'app/shell/tabs/types';

/** The tabs of the Composites view, one for each part that has composite plants. The first one is the id of old links. */
export const COMPOSITES_TABS = ['Composites', 'storage/plants/composites', 'demand/p2x/composites'] as const;
type CompositesTab = typeof COMPOSITES_TABS[number];

export const isCompositesTab = (tab: string): boolean => (COMPOSITES_TABS as readonly string[]).includes(tab);
export const compositesItem = (tab: CompositesTab): ViewItem => ({ id: tab, label: 'Composites', tab });
