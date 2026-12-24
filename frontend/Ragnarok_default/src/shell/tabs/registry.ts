/**
 * Tab-module registry: every first-party module tab. All of them are always in the menu bar.
 *
 * Module ≠ plugin: see `src/shell/tabs/types.ts`.
 */
import type { WorkspaceTab } from 'lib/types';
import type { TabModuleDefinition, TabModuleId } from './types';
import { dataModule } from 'features/model/importers/manifest';
import { forgeModule } from 'features/model/forge/manifest';
import { physicalRiskModule } from 'features/risk/physical_risk/manifest';
import { sitingModule } from 'features/risk/siting/manifest';
import { compositesModule } from 'features/model/plants/manifest';
import { controlPanelModule } from 'features/modules/control_panel/manifest';
import { chainModule } from 'features/run/chain/manifest';
import { marketSimModule } from 'features/market/market_clock/manifest';
import { postAnalysisModule } from 'features/core/settings/postAnalysisManifest';
import { reportingModule } from 'features/studies/reporting/manifest';
import { trainingModule } from 'features/training/manifest';

/** Every registered module, in menu order. */
export const TAB_MODULES: readonly TabModuleDefinition[] = [
  dataModule,
  forgeModule,
  physicalRiskModule,
  sitingModule,
  compositesModule,
  controlPanelModule,
  chainModule,
  marketSimModule,
  postAnalysisModule,
  reportingModule,
  trainingModule,
].sort((a, b) => a.order - b.order);

const MODULE_ID_SET: ReadonlySet<string> = new Set(TAB_MODULES.map((m) => m.id));

/** True when a tab is owned by a built-in module. */
export function isTabModule(tab: WorkspaceTab): tab is TabModuleId {
  return MODULE_ID_SET.has(tab);
}

/**
 * A view that was renamed or became a part of another one opens there: an open tab saved in a project, a `?view=` link or an embedding host may still name it.
 * The part of Siting is chosen by a setting of the project, which the view reads when it opens.
 */
export function movedView(tab: WorkspaceTab): WorkspaceTab {
  if (tab.toLowerCase() === 'p2x') return 'Composites';
  if (tab.toLowerCase() !== 'screening') return tab;
  try { window.localStorage.setItem('ui:siting:view', JSON.stringify('screening')); } catch { /* the view opens on its first part */ }
  return 'Siting';
}
