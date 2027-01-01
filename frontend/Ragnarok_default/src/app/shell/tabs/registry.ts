/**
 * The one list of what the menu bar shows: the `menu.tsx` of every function folder, in the order of use.
 *
 * The bar, the pages, links between views, saved tabs and the labels in the tutorials all read it. A test compares it with
 * the folders of `src`, so a new function folder needs its `menu.tsx` and one line here.
 */
import type { WorkspaceTab } from 'app/types';
import { menu as modelFiles } from 'file/files/menu';
import { menu as fileLog } from 'file/log/menu';
import { menu as modelBuild } from 'model/build/menu';
import { menu as modelCheck } from 'model/check/menu';
import { menu as modelEditor } from 'model/editor/menu';
import { menu as modelTime } from 'model/time/menu';
import { menu as networkReduction } from 'component/network/reduction/menu';
import { menu as networkLineRating } from 'component/network/line_rating/menu';
import { menu as networkSecurity } from 'component/network/security/menu';
import { menu as networkOutages } from 'component/network/outages/menu';
import { menu as networkExpansion } from 'component/network/expansion/menu';
import { menu as generationPlants } from 'component/generation/plants/menu';
import { menu as generationOutages } from 'component/generation/outages/menu';
import { menu as generationRetirement } from 'component/generation/retirement/menu';
import { menu as generationExpansion } from 'component/generation/expansion/menu';
import { menu as renewablesSiting } from 'component/renewables/siting/menu';
import { menu as renewablesOutages } from 'component/renewables/outages/menu';
import { menu as renewablesRetirement } from 'component/renewables/retirement/menu';
import { menu as renewablesExpansion } from 'component/renewables/expansion/menu';
import { menu as storagePlants } from 'component/storage/plants/menu';
import { menu as storageOutages } from 'component/storage/outages/menu';
import { menu as storageRetirement } from 'component/storage/retirement/menu';
import { menu as storageExpansion } from 'component/storage/expansion/menu';
import { menu as demandForecast } from 'component/demand/forecast/menu';
import { menu as demandFlexible } from 'component/demand/flexible/menu';
import { menu as demandEv } from 'component/demand/ev/menu';
import { menu as demandP2x } from 'component/demand/p2x/menu';
import { menu as modelComposites } from 'component/composites/menu';
import { menu as marketFuel } from 'market/market/fuel/menu';
import { menu as marketRules } from 'market/market/rules/menu';
import { menu as marketCompanies } from 'market/market/companies/menu';
import { menu as marketReserves } from 'market/market/reserves/menu';
import { menu as marketCapacity } from 'market/market/capacity/menu';
import { menu as marketContracts } from 'market/market/contracts/menu';
import { menu as marketDayAhead } from 'market/market/day_ahead/menu';
import { menu as policyCarbon } from 'market/policy/carbon/menu';
import { menu as policyLimits } from 'market/policy/limits/menu';
import { menu as policySupport } from 'market/policy/support/menu';
import { menu as policyConstraints } from 'market/policy/constraints/menu';
import { menu as marketProcurement } from 'market/procurement/menu';
import { menu as structureHorizon } from 'structure/horizon/menu';
import { menu as structureStages } from 'structure/stages/menu';
import { menu as toolsData } from 'tools/data/menu';
import { menu as toolsForge } from 'tools/forge/menu';
import { menu as toolsMaster } from 'tools/master/menu';
import { menu as runQueue } from 'run/queue/menu';
import { menu as runScenarios } from 'run/scenarios/menu';
import { menu as runFlow } from 'run/flow/menu';
import { menu as resultsHistory } from 'results/results/history/menu';
import { menu as resultsAnalytics } from 'results/results/analytics/menu';
import { menu as resultsReporting } from 'results/results/reporting/menu';
import { menu as analysisReliability } from 'results/analysis/reliability/menu';
import { menu as analysisPrices } from 'results/analysis/prices/menu';
import { menu as analysisCompany } from 'results/analysis/company/menu';
import { menu as analysisBidding } from 'results/analysis/bidding/menu';
import { menu as analysisContracts } from 'results/analysis/contracts/menu';
import { menu as analysisClimateRisk } from 'results/analysis/climate_risk/menu';
import { menu as training } from 'training/menu';
import { menu as plugins } from 'plugins/menu';
import { menu as settings } from 'settings/menu';
import { isView, type FunctionMenu, type MenuItem } from './types';
import { GROUPS } from './parts';

export const FUNCTIONS: readonly FunctionMenu[] = [
  modelFiles, fileLog,
  modelBuild, modelCheck, modelEditor, modelTime,
  networkReduction, networkLineRating, networkSecurity, networkOutages, networkExpansion,
  generationPlants, generationOutages, generationRetirement, generationExpansion,
  renewablesSiting, renewablesOutages, renewablesRetirement, renewablesExpansion,
  storagePlants, storageOutages, storageRetirement, storageExpansion,
  demandForecast, demandFlexible, demandEv, demandP2x,
  modelComposites,
  marketFuel, marketRules, marketCompanies, marketReserves, marketCapacity, marketContracts, marketDayAhead,
  policyCarbon, policyLimits, policySupport, policyConstraints,
  marketProcurement,
  structureHorizon, structureStages,
  toolsData, toolsForge, toolsMaster,
  runQueue, runScenarios, runFlow,
  resultsHistory, resultsAnalytics, resultsReporting,
  analysisReliability, analysisPrices, analysisCompany, analysisBidding, analysisContracts, analysisClimateRisk,
  training,
  plugins,
  settings,
];

/** The tab of a function's own sections. A function that is one whole view has the tab of that view. */
export function sectionTab(fn: FunctionMenu): WorkspaceTab {
  if (fn.id === 'settings') return 'Settings';
  return fn.items.length > 0 && fn.items.every(isView) ? fn.items[0].tab : fn.id === 'plugins' ? 'plugins/modules' : fn.id;
}
export const tabOf = (fn: FunctionMenu, item: MenuItem): WorkspaceTab => (isView(item) ? item.tab : sectionTab(fn));

/** Every tab a function answers to, its first item's first. */
export const tabsOf = (fn: FunctionMenu): WorkspaceTab[] => (
  Array.from(new Set(fn.items.map((i) => tabOf(fn, i))))
);
export const functionOfTab = (tab: WorkspaceTab): FunctionMenu | undefined => FUNCTIONS.find((f) => tabsOf(f).includes(tab));

/** Where a section or view is. One that several parts show is found in the first of them, unless `fnId` names one. */
export function placeOf(id: string, fnId?: string): { fn: FunctionMenu; item: MenuItem } | undefined {
  for (const fn of fnId ? FUNCTIONS.filter((f) => f.id === fnId) : FUNCTIONS) {
    const item = fn.items.find((i) => i.id === id);
    if (item) return { fn, item };
  }
  return undefined;
}

/** The project key that holds the open item of a function. */
export const storageKeyOf = (fn: FunctionMenu): string => fn.storageKey ?? `ui:menu:${fn.id}`;

/** The place of a function in the menus, as its folder says: the group, and the part when the group has parts. A part at the right of the bar has none. */
export function menuOf(fn: FunctionMenu): { group?: string; part?: string } {
  const names = fn.folder.split('/');
  return names.length > 1 ? { group: names[0], part: names.length > 2 ? names[1] : undefined } : {};
}

/** "Market → Policy → Carbon", as the menus read; a part at the right of the bar has only its name. */
export function functionLabel(fn: FunctionMenu): string {
  const { group: groupId, part: partId } = menuOf(fn);
  const group = GROUPS.find((g) => g.id === groupId);
  const part = group?.parts.find((p) => p.id === partId);
  return [group?.label, part?.label, fn.label].filter(Boolean).join(' → ');
}
