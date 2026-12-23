/**
 * Tab-module registry — every first-party module tab, and the enablement
 * helpers the shell uses to compose a workspace.
 *
 * Modules are toggled from Settings → Modules; the chosen set persists in
 * `AppSettings.enabledModules` as a comma-separated id list (a plain string so
 * it survives the key/value RAGNAROK_Settings sheet of a project export, whose
 * cells are primitives). An absent value means "all modules" — the state of
 * the app before modules existed — so old settings and old project files keep
 * every tab. A module with `defaultOff` is never part of "all": the user turns it on.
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

/** True when a tab is owned by a module (and can therefore be disabled). */
export function isTabModule(tab: WorkspaceTab): tab is TabModuleId {
  return MODULE_ID_SET.has(tab);
}

/** The default setting value: every module that is on by default (pre-modules behaviour). */
export function defaultEnabledModulesCsv(): string {
  return TAB_MODULES.filter((m) => !m.defaultOff).map((m) => m.id).join(',');
}

/**
 * Parse the persisted csv into the enabled-module set.
 *
 * `undefined`/`null` (setting predates modules) → all modules that are on by default. An empty string
 * is a deliberate "none". Unknown ids — a renamed module, a file from a newer
 * version — are dropped rather than kept as dead entries.
 */
export function parseEnabledModules(
  csv: string | null | undefined,
): ReadonlySet<TabModuleId> {
  if (csv === null || csv === undefined) {
    return new Set(TAB_MODULES.filter((m) => !m.defaultOff).map((m) => m.id));
  }
  const ids = csv
    .split(',')
    .map((s) => s.trim())
    .map((s) => MODULE_ALIASES[s] ?? s)
    .filter((s): s is TabModuleId => MODULE_ID_SET.has(s));
  return new Set(ids);
}

/** Serialise an enabled set back to the persisted csv (registry order). */
export function serializeEnabledModules(enabled: ReadonlySet<TabModuleId>): string {
  return TAB_MODULES.filter((m) => enabled.has(m.id)).map((m) => m.id).join(',');
}

/** Module ids that were renamed or merged: a saved list naming the old id turns the new one on. */
const MODULE_ALIASES: Readonly<Record<string, string>> = { P2X: 'Composites', Screening: 'Siting' };

/**
 * A view that became a part of another one opens there: an open tab saved in a project, a `?view=` link or an embedding host may still name it.
 * The part is chosen by a setting of the project, which the view reads when it opens.
 */
export function movedView(tab: WorkspaceTab): WorkspaceTab {
  if (tab.toLowerCase() !== 'screening') return tab;
  try { window.localStorage.setItem('ui:siting:view', JSON.stringify('screening')); } catch { /* the view opens on its first part */ }
  return 'Siting';
}

/** Modules that existed before `seenModules` was recorded and were all offered then: a legacy list that omits one omitted it on purpose. */
const SEEN_BEFORE_TRACKING: readonly string[] = ['Data', 'Forge', 'PhysicalRisk', 'Siting', 'PostAnalysis', 'Training'];

const splitIds = (csv: string): string[] => csv.split(',').map((s) => s.trim()).filter(Boolean).map((s) => MODULE_ALIASES[s] ?? s);

/**
 * Reconcile a saved enabled list with the registry. Every registered module the user has not yet been offered (not in `seenCsv`) is
 * switched on once and recorded as seen, so a module added after the list was saved appears; a module in `seenCsv` but not in the
 * enabled list was turned off by the user and stays off. `seenCsv` undefined = a list saved before tracking existed: the modules
 * in it and the oldest ones count as seen. Unknown ids are dropped. A module with `defaultOff` is recorded as seen and stays off.
 */
export function reconcileEnabledModules(enabledCsv: string, seenCsv: string | undefined): { enabledModules: string; seenModules: string } {
  const enabled = new Set(splitIds(enabledCsv).filter((id) => MODULE_ID_SET.has(id)));
  const seen = new Set(seenCsv === undefined ? [...SEEN_BEFORE_TRACKING, ...Array.from(enabled)] : splitIds(seenCsv));
  for (const m of TAB_MODULES) {
    if (!seen.has(m.id)) { if (!m.defaultOff) enabled.add(m.id); seen.add(m.id); }
  }
  const order = (set: Set<string>) => TAB_MODULES.filter((m) => set.has(m.id)).map((m) => m.id).join(',');
  return { enabledModules: order(enabled), seenModules: order(seen) };
}
