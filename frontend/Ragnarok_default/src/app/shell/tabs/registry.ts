/**
 * The one list of what the menu bar shows: the `menu.tsx` of every function folder, in the order of use.
 *
 * The bar, the pages, links between views, saved tabs and the labels in the tutorials all read it. A test compares it with
 * the folders of `src`, so a new function folder needs its `menu.tsx` and one line here.
 */
import type { WorkspaceTab } from 'app/types';
import { menu as modelBuild } from 'model/build/menu';
import { menu as modelEditor } from 'model/editor/menu';
import { menu as modelComposites } from 'model/composites/menu';
import { menu as modelTime } from 'model/time/menu';
import { menu as modelFiles } from 'model/files/menu';
import { menu as modelCheck } from 'model/check/menu';
import { menu as modelLog } from 'model/log/menu';
import { menu as networkReduction } from 'network/reduction/menu';
import { menu as networkLineRating } from 'network/line_rating/menu';
import { menu as networkSecurity } from 'network/security/menu';
import { menu as networkOutages } from 'network/outages/menu';
import { menu as networkExpansion } from 'network/expansion/menu';
import { menu as networkLog } from 'network/log/menu';
import { menu as generationPlants } from 'generation/plants/menu';
import { menu as generationOutages } from 'generation/outages/menu';
import { menu as generationRetirement } from 'generation/retirement/menu';
import { menu as generationExpansion } from 'generation/expansion/menu';
import { menu as generationLog } from 'generation/log/menu';
import { menu as renewablesSiting } from 'renewables/siting/menu';
import { menu as renewablesOutages } from 'renewables/outages/menu';
import { menu as renewablesRetirement } from 'renewables/retirement/menu';
import { menu as renewablesExpansion } from 'renewables/expansion/menu';
import { menu as renewablesLog } from 'renewables/log/menu';
import { menu as storagePlants } from 'storage/plants/menu';
import { menu as storageOutages } from 'storage/outages/menu';
import { menu as storageRetirement } from 'storage/retirement/menu';
import { menu as storageExpansion } from 'storage/expansion/menu';
import { menu as storageLog } from 'storage/log/menu';
import { menu as demandForecast } from 'demand/forecast/menu';
import { menu as demandFlexible } from 'demand/flexible/menu';
import { menu as demandEv } from 'demand/ev/menu';
import { menu as demandP2x } from 'demand/p2x/menu';
import { menu as demandLog } from 'demand/log/menu';
import { menu as marketFuel } from 'market/fuel/menu';
import { menu as marketRules } from 'market/rules/menu';
import { menu as marketCompanies } from 'market/companies/menu';
import { menu as marketReserves } from 'market/reserves/menu';
import { menu as marketCapacity } from 'market/capacity/menu';
import { menu as marketContracts } from 'market/contracts/menu';
import { menu as policyCarbon } from 'policy/carbon/menu';
import { menu as policyLimits } from 'policy/limits/menu';
import { menu as policySupport } from 'policy/support/menu';
import { menu as policyConstraints } from 'policy/constraints/menu';
import { menu as policyLog } from 'policy/log/menu';
import { menu as structureHorizon } from 'structure/horizon/menu';
import { menu as structureStages } from 'structure/stages/menu';
import { menu as structureDayAhead } from 'structure/day_ahead/menu';
import { menu as runScenarios } from 'run/scenarios/menu';
import { menu as runQueue } from 'run/queue/menu';
import { menu as resultsHistory } from 'results/history/menu';
import { menu as resultsAnalytics } from 'results/analytics/menu';
import { menu as resultsReporting } from 'results/reporting/menu';
import { menu as analysisReliability } from 'analysis/reliability/menu';
import { menu as analysisPrices } from 'analysis/prices/menu';
import { menu as analysisCompany } from 'analysis/company/menu';
import { menu as analysisBidding } from 'analysis/bidding/menu';
import { menu as analysisContracts } from 'analysis/contracts/menu';
import { menu as analysisClimateRisk } from 'analysis/climate_risk/menu';
import { menu as toolsData } from 'tools/data/menu';
import { menu as toolsForge } from 'tools/forge/menu';
import { menu as toolsMaster } from 'tools/master/menu';
import { menu as training } from 'training/menu';
import { menu as plugins } from 'plugins/menu';
import { menu as settings } from 'settings/menu';
import { isView, type FunctionMenu, type MenuItem } from './types';
import { PARTS } from './parts';

export const FUNCTIONS: readonly FunctionMenu[] = [
  modelBuild, modelEditor, modelComposites, modelTime, modelFiles, modelCheck, modelLog,
  networkReduction, networkLineRating, networkSecurity, networkOutages, networkExpansion, networkLog,
  generationPlants, generationOutages, generationRetirement, generationExpansion, generationLog,
  renewablesSiting, renewablesOutages, renewablesRetirement, renewablesExpansion, renewablesLog,
  storagePlants, storageOutages, storageRetirement, storageExpansion, storageLog,
  demandForecast, demandFlexible, demandEv, demandP2x, demandLog,
  marketFuel, marketRules, marketCompanies, marketReserves, marketCapacity, marketContracts,
  policyCarbon, policyLimits, policySupport, policyConstraints, policyLog,
  structureHorizon, structureStages, structureDayAhead,
  runScenarios, runQueue,
  resultsHistory, resultsAnalytics, resultsReporting,
  analysisReliability, analysisPrices, analysisCompany, analysisBidding, analysisContracts, analysisClimateRisk,
  toolsData, toolsForge, toolsMaster,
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

/** "Policy → Carbon", as the menus read; a part at the right of the bar has only its name. */
export function functionLabel(fn: FunctionMenu): string {
  const part = PARTS.find((p) => fn.id.startsWith(`${p.id}/`));
  return part ? `${part.label} → ${fn.label}` : fn.label;
}
