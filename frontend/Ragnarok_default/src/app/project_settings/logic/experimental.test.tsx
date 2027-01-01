/** Experimental functions: single-source sync, Settings default off, menu marking, and saved-project access. */
import fs from 'fs';
import path from 'path';
import React from 'react';
import { afterEach, beforeEach, describe, expect, it, jest } from '@jest/globals';
import { SETTINGS_DEFAULTS } from 'app/constants';
import { click, mount, settle, stubFetch, type Mounted } from 'app/testing/dom';
import { FunctionPage } from 'app/shell/FunctionPage';
import { GroupMenus } from 'app/shell/MenuBar';
import { FUNCTIONS } from 'app/shell/tabs/registry';
import { viewsOf, viewsOnOffer } from 'app/shell/tabs/viewsOnOffer';
import type { SectionProps } from 'app/shell/tabs/sectionProps';
import { useViews } from 'app/shell/useViews';
import { refusalText } from 'app/utils/postJson';
import { ExperimentalProjectBanner } from '../ExperimentalBanner';
import {
  experimentalEntriesUsedByProject,
  getExperimentalEntries,
  isExperimentalItem,
  resetExperimentalConfig,
  type ExperimentalConfig,
} from './experimental';

jest.mock('app/charts/echarts/useEChart', () => ({ useEChart: () => ({ current: null }) }));

const BACKEND_JSON = path.resolve(process.cwd(), '../../backend/data/config/experimental.json');

let m: Mounted | null = null;
beforeEach(() => {
  window.localStorage.clear();
  resetExperimentalConfig();
  stubFetch(() => ({ json: { modules: [] } }));
});
afterEach(async () => {
  await m?.unmount();
  m = null;
});

describe('a refused run', () => {
  const answer = (body: string) => ({ json: async () => JSON.parse(body) }) as unknown as Response;

  it('is shown with the reason of the server', async () => {
    const said = 'The run was not started: The run uses experimental functions while they are off in this project: Flexible demand (demandResponseConfig).';
    expect(await refusalText(answer(JSON.stringify({ detail: said })), 'Failed')).toBe(said);
    expect(await refusalText(answer('<html>'), 'Failed')).toBe('Failed');
  });
});

describe('experimental registry and defaults', () => {
  it('defaults showExperimental to false for new projects', () => {
    expect(SETTINGS_DEFAULTS.showExperimental).toBe(false);
  });

  it('keeps the frontend fallback in sync with backend/data/config/experimental.json', () => {
    const disk = JSON.parse(fs.readFileSync(BACKEND_JSON, 'utf8')) as ExperimentalConfig;
    const summary = (entries: ExperimentalConfig['entries']) => entries.map((e) => ({
      id: e.id,
      function: e.function,
      items: e.items,
      options: e.options ?? [],
      sheets: e.sheets ?? [],
    }));
    expect(summary(Array.from(getExperimentalEntries()))).toEqual(summary(disk.entries));
  });
});

describe('menu bar and function page visibility', () => {
  const FULLY_EXPERIMENTAL = [
    'structure/stages',
    'market/rules',
    'market/companies',
    'market/contracts',
    'policy/support',
    'analysis/climate_risk',
    'analysis/reliability',
    'run/flow',
    'model/composites',
    'demand/p2x',
    'market/fuel',
    'market/capacity',
    'market/procurement',
    'market/day_ahead',
  ];

  it('keeps every function in the menus when off, greyed where it is experimental, and only marks them when on', async () => {
    const off = viewsOnOffer([], { showExperimental: false });
    const on = viewsOnOffer([], { showExperimental: true });
    const places = (v: typeof on) => v.groups.map((g) => [g.id, g.parts.map((p) => [p.id, p.views.map((x) => x.id)]), g.views.map((x) => x.id)]);
    expect(places(off)).toEqual(places(on));
    const offViews = off.groups.flatMap(viewsOf);
    for (const id of FULLY_EXPERIMENTAL) expect(offViews.find((v) => v.id === id)?.off).toBe(true);
    for (const id of ['analysis/bidding', 'policy/carbon', 'structure/horizon', 'network/security']) expect(offViews.find((v) => v.id === id)?.off).toBeUndefined();
    expect(on.groups.flatMap(viewsOf).some((v) => v.off)).toBe(false);

    const onViews = viewsOnOffer([], { showExperimental: true }).groups.flatMap(viewsOf);
    for (const id of FULLY_EXPERIMENTAL) {
      expect(onViews.find((v) => v.id === id)?.experimental).toBe(true);
    }
    expect(onViews.find((v) => v.id === 'analysis/bidding')?.experimental).toBeUndefined();
    expect(onViews.find((v) => v.id === 'policy/carbon')?.experimental).toBeUndefined();

    // MenuBar renders Experimental badge on experimental entries when enabled.
    const { groups } = viewsOnOffer([], { showExperimental: true });
    m = await mount(
      <GroupMenus groups={groups} tab="Welcome" onOpen={() => {}} validateResult={null} pluginCount={0} />,
    );
    await settle();
    await click(document.querySelector('[data-tour="area-results"]'));
    await click(document.querySelector('[role="menu"] [data-tour="part-analysis"]'));
    const expMenu = document.querySelector('[role="menu"] [data-tour="nav-analysis-reliability"]');
    expect(expMenu?.classList.contains('is-experimental')).toBe(true);
    expect(expMenu?.querySelector('.experimental-badge')?.textContent).toBe('Experimental');
  });

  it('greys experimental items in mixed functions when off, and marks them when on', async () => {
    window.localStorage.setItem('ui:app:tab', JSON.stringify('analysis/bidding'));

    const sections = {
      model: { generators: [], buses: [], carriers: [], loads: [], lines: [], transformers: [], links: [], storage_units: [], stores: [], snapshots: [], global_constraints: [] },
      merchantConfig: { enabled: false, owner: '', priceSource: 'lmp' },
      onMerchantConfigChange: () => {},
      bidStrategyConfig: { enabled: false, mode: 'fixed', owner: '', markupType: 'pct', markup: 0 },
      onBidStrategyConfigChange: () => {},
      rollingConfig: { enabled: false },
      stochasticConfig: { enabled: false },
      sclopfConfig: { enabled: false },
      samplingConfig: { enabled: false },
      powerFlowConfig: { enabled: false },
      contingencyConfig: { enabled: false },
      merchantOwners: [],
      ownerColumn: 'owner',
      onOwnerColumnChange: () => {},
      currencySymbol: '$',
    } as unknown as SectionProps;

    function Probe({ showExperimental }: { showExperimental: boolean }) {
      const views = useViews(showExperimental);
      return <FunctionPage views={views} sections={sections}><div /></FunctionPage>;
    }

    m = await mount(<Probe showExperimental={false} />);
    await settle();
    const offItems = Array.from(document.querySelectorAll('[data-settings-section]'))
      .map((el) => el.getAttribute('data-settings-section'));
    expect(offItems).toEqual(['merchant', 'bidding']);
    expect(document.querySelector('[data-settings-section="bidding"]')?.classList.contains('is-off')).toBe(true);
    // The page opens at an item that can be used.
    expect(document.querySelector('[aria-current="page"]')?.getAttribute('data-settings-section')).toBe('merchant');

    await m.rerender(<Probe showExperimental />);
    await settle();
    const onItems = Array.from(document.querySelectorAll('[data-settings-section]'))
      .map((el) => el.getAttribute('data-settings-section'));
    expect(onItems).toEqual(['merchant', 'bidding']);
    const bidBtn = document.querySelector('[data-settings-section="bidding"]');
    expect(bidBtn?.classList.contains('is-experimental')).toBe(true);
    expect(bidBtn?.classList.contains('is-off')).toBe(false);
    expect(bidBtn?.querySelector('.experimental-badge')?.textContent).toBe('Experimental');
    expect(isExperimentalItem('analysis/bidding', 'bidding')).toBe(true);
    expect(isExperimentalItem('analysis/bidding', 'merchant')).toBe(false);
  });

  it('keeps a saved project open on an experimental tab when off, says that a run is refused, and offers to enable', async () => {
    window.localStorage.setItem('ui:app:tab', JSON.stringify('PhysicalRisk'));
    let enabled = false;
    const sections = {
      showExperimental: false,
      onShowExperimentalChange: (v: boolean) => { enabled = v; },
    } as unknown as SectionProps;

    function Probe() {
      const views = useViews(false);
      return <FunctionPage views={views} sections={sections}><output>risk-view</output></FunctionPage>;
    }

    m = await mount(<Probe />);
    await settle();
    expect(document.querySelector('output')?.textContent).toBe('risk-view');
    const notice = document.querySelector('.experimental-notice');
    expect(notice?.textContent).toContain('Physical risk');
    expect(notice?.textContent).toContain('a run that uses it is refused');
    const btn = notice?.querySelector('button') ?? null;
    expect(btn?.textContent).toContain('Enable experimental functions');
    await click(btn);
    expect(enabled).toBe(true);
  });

  it('marks every item of the components, market, policy and structure but the ones that are open', () => {
    const open = FUNCTIONS
      .filter((f) => /^(component|market|structure)\//.test(f.folder))
      .flatMap((f) => f.items.filter((i) => !isExperimentalItem(f.id, i.id)).map((i) => `${f.id}:${i.id}`));
    expect(open.sort()).toEqual([
      'market/reserves:reserve', 'network/expansion:iterativeExpansion', 'network/reduction:forge:cluster',
      'network/security:contingency', 'network/security:powerflow', 'network/security:sclopf',
      'policy/carbon:carbon', 'policy/constraints:constraints', 'policy/constraints:constraintsAdvanced', 'policy/limits:annualBudgets',
      'structure/horizon:mga', 'structure/horizon:planning', 'structure/horizon:riskTwoStage', 'structure/horizon:rolling', 'structure/horizon:stochastic', 'structure/horizon:window',
    ]);
    // Every item of the register is one the menu has.
    for (const e of getExperimentalEntries()) {
      const items = FUNCTIONS.find((f) => f.id === e.function)?.items.map((i) => i.id);
      expect(items).toEqual(expect.arrayContaining(e.items));
    }
  });

  it('counts an option or a sheet as used only when it is on', () => {
    const ids = (model: Record<string, unknown>, options: Record<string, unknown>) => experimentalEntriesUsedByProject(model, options).map((e) => e.id);
    expect(ids({ RAGNAROK_Sampling: [{ enabled: false }] }, { samplingConfig: { enabled: false }, twoStage: false })).toEqual([]);
    expect(ids({ RAGNAROK_Sampling: [{ enabled: true }] }, {})).toEqual(['horizon-sampling']);
    expect(ids({ RAGNAROK_Rolling: [{ enabled: true }] }, { riskPreference: { alpha: 0.95, omega: 0.5 }, twoStage: true })).toEqual(['horizon-two-stage']);
    expect(ids({}, { retirementConfig: { enabled: false, parts: { storage: { enabled: true } } } })).toEqual(['generation-retirement']);
  });

  it('detects experimental features used by a saved project and renders the project banner', async () => {
    const used = experimentalEntriesUsedByProject(
      { RAGNAROK_SimActors: [{ name: 'A' }] },
      { outageMcConfig: { enabled: true } },
    );
    expect(used.map((e) => e.id)).toEqual(['actor-market-stages', 'reliability-analysis']);

    let clicked = false;
    m = await mount(<ExperimentalProjectBanner entries={used} onEnable={() => { clicked = true; }} />);
    await settle();
    const banner = document.querySelector('.experimental-project-banner');
    expect(banner?.textContent).toContain('Actor market');
    expect(banner?.textContent).toContain('A run that uses them is refused');
    await click(banner?.querySelector('button') ?? null);
    expect(clicked).toBe(true);
  });
});
