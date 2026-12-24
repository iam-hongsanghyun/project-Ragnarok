/**
 * Tab-module registry: every first-party module tab. All of them are always in the menu bar.
 *
 * Module ≠ plugin: see `src/app/shell/tabs/types.ts`.
 */
import type { WorkspaceTab } from 'app/types';
import type { TabModuleDefinition, TabModuleId } from './types';
import { dataModule } from 'tools/data/manifest';
import { forgeModule } from 'tools/forge/manifest';
import { physicalRiskModule } from 'analysis/climate_risk/manifest';
import { sitingModule } from 'renewables/siting/manifest';
import { compositesModule } from 'app/composites/manifest';
import { controlPanelModule } from 'policy/constraints/control_panel/manifest';
import { chainModule } from 'structure/stages/chain/manifest';
import { marketSimModule } from 'structure/stages/market_clock/manifest';
import { postAnalysisModule } from 'analysis/postAnalysisManifest';
import { reportingModule } from 'results/reporting/manifest';
import { trainingModule } from 'training/manifest';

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
