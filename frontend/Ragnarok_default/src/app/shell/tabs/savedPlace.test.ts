/** Projects, links and hosts keep the tab ids and section ids of the old menu: each still opens what it named. */
import { beforeEach, describe, expect, it, jest } from '@jest/globals';
import { LOG_PARTS } from 'app/log/parts';
import { isView } from './types';
import { FUNCTIONS, functionOfTab, placeOf } from './registry';
import { isKnownTab, NAVIGABLE_TABS, placeOfFunction, savedPlace } from './savedPlace';

jest.mock('app/charts/echarts/useEChart', () => ({ useEChart: () => ({ current: null }) }));

beforeEach(() => window.localStorage.clear());
const keep = (key: string, value: unknown) => window.localStorage.setItem(key, JSON.stringify(value));

/** The sections of the old Settings, Market & Policy and Post-analysis, with the function that shows each today. */
const SETTINGS: Record<string, string> = {
  scenarios: 'run/scenarios', window: 'structure/horizon', planning: 'structure/horizon', rolling: 'structure/horizon', dayAhead: 'market/day_ahead',
  retirement: 'generation/retirement', capacityMarket: 'market/capacity', demandResponse: 'demand/flexible', evFleets: 'demand/ev',
  stochastic: 'structure/horizon', sclopf: 'network/security', riskTwoStage: 'structure/horizon', iterativeExpansion: 'network/expansion', cofiring: 'generation/plants',
  reserve: 'market/reserves', outageMc: 'analysis/reliability', correlatedSampling: 'analysis/reliability', ramp: 'generation/plants', elcc: 'analysis/reliability',
  convergence: 'analysis/reliability', lmpDecomposition: 'analysis/prices', powerflow: 'network/security', marketsim: 'market/rules', contingency: 'network/security',
  mga: 'structure/horizon', solver: 'run/queue', modules: 'plugins',
  apiKeys: 'settings', appearance: 'settings', projectDefaults: 'settings', limits: 'settings', sessions: 'settings',
};
const MARKET: Record<string, string> = {
  carbon: 'policy/carbon', pollutants: 'policy/carbon', fuelContracts: 'market/fuel', annualBudgets: 'policy/limits', constraints: 'policy/constraints', constraintsAdvanced: 'policy/constraints',
};
const ANALYSIS: Record<string, string> = {
  decisions: 'analysis/company', company: 'analysis/company', merchant: 'analysis/bidding', bidding: 'analysis/bidding', ppa: 'analysis/contracts',
  assetSwap: 'analysis/company', ess: 'analysis/company',
};

describe('the old sections but Hedging mix', () => {
  it('are all here', () => expect(Object.keys({ ...SETTINGS, ...MARKET, ...ANALYSIS })).toHaveLength(45));

  it('have one place each; only Retirement is under every part that has plants, with the plants of that part', () => {
    const places = Object.entries({ ...SETTINGS, ...MARKET, ...ANALYSIS }).map(([id, fnId]) => [id, fnId, FUNCTIONS.filter((f) => f.items.some((i) => i.id === id)).map((f) => f.id)] as const);
    for (const [id, fnId, at] of places) expect([id, at]).toEqual([id, id === 'retirement' ? ['generation/retirement', 'renewables/retirement', 'storage/retirement'] : [fnId]]);
  });

  const opens = (tab: string, key: string, sections: Record<string, string>) => it(`a project saved on ${tab} opens the section that was open`, () => {
    for (const [id, fnId] of Object.entries(sections)) {
      window.localStorage.clear();
      keep(key, id);
      const place = savedPlace(tab);
      for (const [k, v] of place.set) keep(k, v);
      expect([id, functionOfTab(place.tab)?.id]).toEqual([id, fnId]);
      // The page draws the item the function keeps as its open one.
      const { fn, item } = placeOf(id, fnId)!;
      expect(isView(item)).toBe(false);
      expect(JSON.parse(window.localStorage.getItem(fn.storageKey ?? `ui:menu:${fn.id}`) ?? 'null')).toBe(id);
    }
  });
  opens('Settings', 'ui:settings-section', SETTINGS);
  opens('Market', 'ui:market-section', MARKET);
  opens('PostAnalysis', 'ui:analysis-section', ANALYSIS);
});

it('Hedging mix opens the offers of Procurement, which show what the form held', () => {
  const offers = { tab: 'market/procurement', set: [['ui:menu:market/procurement', 'procurementOffers']] };
  keep('ui:analysis-section', 'procurement');
  expect(savedPlace('PostAnalysis')).toEqual(offers);
  keep('ui:menu:analysis/contracts', 'procurement');
  const place = savedPlace('analysis/contracts');
  expect(place).toEqual({ ...offers, set: [...offers.set, ['ui:menu:analysis/contracts', 'ppa']] });
  for (const [k, v] of place.set) keep(k, v);
  expect(savedPlace('analysis/contracts')).toEqual({ tab: 'analysis/contracts', set: [] });
});

describe('the old tabs', () => {
  it('are 18, and two older names', () => {
    const old = ['Data', 'Build', 'Model', 'Composites', 'Forge', 'Market', 'ControlPanel', 'Chain', 'MarketSim', 'Analytics', 'PostAnalysis', 'Reporting', 'History', 'PhysicalRisk', 'Siting', 'Training', 'Plugins', 'Settings'];
    expect(old).toHaveLength(18);
    expect([...old, 'P2X', 'Screening'].filter((t) => !NAVIGABLE_TABS.includes(t) || !isKnownTab(savedPlace(t).tab))).toEqual([]);
  });

  it.each([
    ['Data', 'tools/data'], ['Build', 'model/build'], ['Model', 'model/editor'], ['Composites', 'model/composites'], ['Forge', 'tools/forge'],
    ['Market', 'market/fuel'], ['ControlPanel', 'policy/constraints'], ['Chain', 'structure/stages'], ['MarketSim', 'structure/stages'],
    ['Analytics', 'results/analytics'], ['PostAnalysis', 'analysis/company'], ['Reporting', 'results/reporting'], ['History', 'results/history'],
    ['PhysicalRisk', 'analysis/climate_risk'], ['Siting', 'renewables/siting'], ['Training', 'training'], ['Plugins', 'plugins'], ['Settings', 'settings'],
    ['P2X', 'demand/p2x'], ['Screening', 'renewables/siting'],
  ])('%s opens %s, in any case', (tab, fn) => {
    for (const typed of [tab, tab.toLowerCase()]) {
      const place = savedPlace(typed);
      expect(functionOfTab(place.tab)?.id).toBe(fn);
      expect(isKnownTab(place.tab)).toBe(true);
    }
    expect(NAVIGABLE_TABS).toContain(tab);
  });

  it('follow a tool, a list or a screen that left them, once', () => {
    const goes = (tab: string, key: string, value: string, fn: string, item: string) => {
      window.localStorage.clear();
      keep(key, value);
      const place = savedPlace(tab);
      expect(functionOfTab(place.tab)?.id).toBe(fn);
      expect(place.set[0]).toEqual([`ui:menu:${fn}`, item]);
      for (const [k, v] of place.set) keep(k, v);
      expect(savedPlace(tab)).toEqual({ tab, set: [] });
    };
    goes('Forge', 'ui:forge-operation', 'forecast', 'demand/forecast', 'forge:forecast');
    goes('History', 'ui:history-subtab', 'Queue', 'run/queue', 'queue');
    goes('MarketSim', 'ui:market:tab', 'policies', 'policy/support', 'actorPolicies');
    goes('Settings', 'ui:settings-section', 'solver', 'run/queue', 'solver');
  });

  it('stay where they are when their open part did not move, and leave an unknown id alone', () => {
    keep('ui:forge-operation', 'adjust');
    keep('ui:settings-section', 'limits');
    expect(savedPlace('Forge')).toEqual({ tab: 'Forge', set: [] });
    expect(savedPlace('Settings')).toEqual({ tab: 'Settings', set: [] });
    expect(savedPlace('someModule')).toEqual({ tab: 'someModule', set: [] });
  });
});

describe('Day-ahead, before it went from Structure to Market', () => {
  it.each(['structure/day_ahead', 'Structure/Day_Ahead'])('a project saved on %s opens it in its new place, once', (tab) => {
    keep('ui:menu:structure/day_ahead', 'dayAhead');
    const place = savedPlace(tab);
    expect(place).toEqual({ tab: 'market/day_ahead', set: [['ui:menu:market/day_ahead', 'dayAhead']] });
    expect(functionOfTab(place.tab)?.folder).toBe('market/market/day_ahead');
    expect(savedPlace(place.tab)).toEqual({ tab: 'market/day_ahead', set: [] });
  });

  it('opens without a stored item too, and a link or a host may still name it', () => {
    expect(savedPlace('structure/day_ahead')).toEqual({ tab: 'market/day_ahead', set: [] });
    expect(NAVIGABLE_TABS).toContain('structure/day_ahead');
  });
});

describe('the Log page a part had', () => {
  const parts = ['model', 'network', 'generation', 'renewables', 'storage', 'demand', 'policy'];
  it.each(parts)('of %s opens File, Log with that part chosen, in any case', (part) => {
    for (const typed of [`${part}/log`, `${part}/LOG`]) {
      expect(savedPlace(typed)).toEqual({ tab: 'file/log', set: [['ui:log:part', part]] });
    }
    expect(NAVIGABLE_TABS).toContain(`${part}/log`);
    expect(functionOfTab('file/log')?.folder).toBe('file/log');
  });
  it('is no more once File, Log is open', () => {
    expect(savedPlace('file/log')).toEqual({ tab: 'file/log', set: [] });
    expect(FUNCTIONS.filter((f) => f.folder.endsWith('/log')).map((f) => f.id)).toEqual(['file/log']);
    expect(LOG_PARTS.map((p) => p.id)).toEqual(parts);
  });
});

it('a menu entry opens the item that was open last, and one of the present tabs always', () => {
  keep('ui:menu:policy/carbon', 'pollutants');
  expect(placeOfFunction('policy/carbon')?.tab).toBe('policy/carbon');
  keep('ui:menu:generation/plants', 'ramp');
  expect(placeOfFunction('generation/plants')?.tab).toBe('generation/plants');
  keep('ui:menu:generation/plants', 'gone');
  expect(placeOfFunction('generation/plants')?.tab).toBe('generation/plants/composites');
  for (const f of FUNCTIONS.filter((x) => x.items.length > 0)) expect(savedPlace(placeOfFunction(f.id)!.tab).tab).toBe(placeOfFunction(f.id)!.tab);
});
