/** The views a workspace shows: core, the enabled modules, and the external modules switched on. */
import React from 'react';
import { lineIcon } from 'shared/components/lineIcon';
import { areaOfManifest, type ViewEntry } from './areas';
import { CORE_VIEWS } from './coreViews';
import type { ExternalTabModule } from './external/types';
import { TAB_MODULES } from './registry';
import type { TabModuleId } from './types';

// Shared by all external modules (their code carries no icon): a hexagonal node, a unit that docks into the app.
const EXTERNAL_ICON = lineIcon(<>
  <path d="M10 3 15.6 6.3v6.6L10 16.2 4.4 12.9V6.3Z" />
  <circle cx="10" cy="9.8" r="1.7" />
</>);

/** With the Chain module on, the market simulation is under the switch of that tab and has no entry of its own. */
const inChainTab = (id: TabModuleId, enabled: ReadonlySet<TabModuleId>) => id === 'MarketSim' && enabled.has('Chain');

export function viewsOnOffer(enabledModules: ReadonlySet<TabModuleId>, external: readonly ExternalTabModule[]): ViewEntry[] {
  return [
    ...CORE_VIEWS,
    ...TAB_MODULES.filter((m) => enabledModules.has(m.id) && !inChainTab(m.id, enabledModules)).map((m) => ({
      id: m.id, label: m.label, hint: m.hint, icon: m.icon, order: m.order, place: m.area,
    })),
    ...external.filter((m) => m.enabled).map(({ manifest: m }) => ({
      id: m.id, label: m.label, hint: m.hint ?? m.label, icon: EXTERNAL_ICON, order: m.order ?? 200, place: areaOfManifest(m.area),
    })),
  ];
}
