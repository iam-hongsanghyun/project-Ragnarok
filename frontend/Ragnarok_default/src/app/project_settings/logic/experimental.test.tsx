/** Experimental functions: single-source sync, Settings default off, menu marking, and saved-project access. */
import fs from 'fs';
import path from 'path';
import React, { act } from 'react';
import { afterEach, beforeEach, describe, expect, it, jest } from '@jest/globals';
import { SETTINGS_DEFAULTS } from 'app/constants';
import { click, mount, settle, stubFetch, type Mounted } from 'app/testing/dom';
import { FunctionPage } from 'app/shell/FunctionPage';
import { GroupMenus } from 'app/shell/MenuBar';
import { FUNCTIONS } from 'app/shell/tabs/registry';
import { viewsOf, viewsOnOffer } from 'app/shell/tabs/viewsOnOffer';
import type { SectionProps } from 'app/shell/tabs/sectionProps';
import { useViews, type Views } from 'app/shell/useViews';
import { refusalText } from 'app/utils/postJson';
import { ExperimentalProjectBanner, HiddenPlaceBanner } from '../ExperimentalBanner';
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

  it('leaves out what is experimental when off, at every level, and nothing that still has an item left', () => {
    const off = viewsOnOffer([], { showExperimental: false });
    const on = viewsOnOffer([], { showExperimental: true });
    const ids = (v: typeof on): string[] => v.groups.flatMap(viewsOf).concat(v.single).map((x) => x.id);
    // Against the register: a function is there when one of its items is not in it. One without items opens a dialog.
    const open = FUNCTIONS.filter((f) => f.items.length === 0 || f.items.some((i) => !isExperimentalItem(f.id, i.id))).map((f): string => f.id);
    expect(ids(off)).toEqual(ids(on).filter((id) => open.includes(id)));
    expect(ids(on).filter((id) => !open.includes(id))).toEqual(expect.arrayContaining(FULLY_EXPERIMENTAL));

    // A group or a part is there when one function of it is, and every one that is there has something in it.
    expect(off.groups.map((g) => g.id)).toEqual(on.groups.map((g) => g.id));
    const parts = (v: typeof on) => v.groups.flatMap((g) => g.parts.filter((p) => p.views.length > 0).map((p) => `${g.id}/${p.id}`));
    const gone = parts(on).filter((p) => !parts(off).includes(p));
    expect(gone).toEqual(['component/generation', 'component/renewables', 'component/storage', 'component/demand']);
    expect(off.groups.flatMap((g) => g.parts).every((p) => p.views.length > 0)).toBe(true);

    // Mixed: it stays, without a mark, and its hint does not name what is hidden.
    const carbon = off.groups.flatMap(viewsOf).find((v) => v.id === 'policy/carbon');
    expect([carbon?.experimental, carbon?.hint]).toEqual([undefined, 'Carbon price and its schedule']);
  });

  it('has no experimental entry in the opened menus when off', async () => {
    const { groups } = viewsOnOffer([], { showExperimental: false });
    m = await mount(<GroupMenus groups={groups} tab="Welcome" onOpen={() => {}} validateResult={null} pluginCount={0} />);
    await settle();
    await click(document.querySelector('[data-tour="area-component"]'));
    expect(document.querySelector('[role="menu"] [data-tour="part-network"]')).not.toBeNull();
    expect(document.querySelector('[role="menu"] [data-tour="part-generation"]')).toBeNull();
    expect(document.querySelector('[role="menu"] [data-experimental]')).toBeNull();
  });

  it('marks the experimental entries when on', async () => {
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

  it('leaves experimental items out of mixed functions when off, and marks them when on', async () => {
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
    expect(offItems).toEqual(['merchant']);
    expect(document.body.textContent).not.toContain('Bid strategy');

    await m.rerender(<Probe showExperimental />);
    await settle();
    const onItems = Array.from(document.querySelectorAll('[data-settings-section]'))
      .map((el) => el.getAttribute('data-settings-section'));
    expect(onItems).toEqual(['merchant', 'bidding']);
    const bidBtn = document.querySelector('[data-settings-section="bidding"]');
    expect(bidBtn?.classList.contains('is-experimental')).toBe(true);
    expect(bidBtn?.querySelector('.experimental-badge')?.textContent).toBe('Experimental');
    expect(isExperimentalItem('analysis/bidding', 'bidding')).toBe(true);
    expect(isExperimentalItem('analysis/bidding', 'merchant')).toBe(false);
  });

  describe('a hidden place', () => {
    let views: Views;
    function Probe({ start = false }: { start?: boolean }) {
      const [on, setOn] = React.useState(start);
      views = useViews(on);
      return (
        <>
          {views.hiddenPlace && <HiddenPlaceBanner place={views.hiddenPlace} onEnable={() => { setOn(true); views.openHidden(); }} onClose={views.closeHidden} />}
          <button type="button" data-off onClick={() => setOn(false)} />
          <output>{views.tab}</output>
        </>
      );
    }
    const at = () => document.querySelector('output')?.textContent;
    const banner = () => document.querySelector('.experimental-hidden-banner');
    const kept = (key: string) => JSON.parse(window.localStorage.getItem(key) ?? 'null');

    it('that a project was left on opens a page near it with the reason, and one click opens it after all', async () => {
      window.localStorage.setItem('ui:app:tab', JSON.stringify('PhysicalRisk'));
      m = await mount(<Probe />);
      await settle();
      expect(at()).toMatch(/^analysis\//);
      expect(banner()?.textContent).toContain('Climate risk');
      await click(banner()?.querySelector('button') ?? null);
      await settle();
      expect([at(), banner()]).toEqual(['PhysicalRisk', null]);
    });

    it('in a function with other items opens one of those', async () => {
      window.localStorage.setItem('ui:app:tab', JSON.stringify('policy/carbon'));
      window.localStorage.setItem('ui:menu:policy/carbon', JSON.stringify('pollutants'));
      m = await mount(<Probe />);
      await settle();
      expect([at(), kept('ui:menu:policy/carbon')]).toEqual(['policy/carbon', 'carbon']);
      expect(banner()?.textContent).toContain('SOx, NOx and dust is an experimental function and hidden');
      await click(banner()?.querySelectorAll('button')[1] ?? null);
      expect(banner()).toBeNull();
    });

    it('that a link asks for, or that is open when the switch goes off, does the same', async () => {
      m = await mount(<Probe start />);
      await settle();
      await act(async () => views.openItem('ramp'));
      expect(at()).toBe('generation/plants');
      await click(document.querySelector('[data-off]'));
      await settle();
      expect(at()).toMatch(/^network\//);
      expect(banner()?.textContent).toContain('Generation');
      await act(async () => views.openFunction('policy/limits'));
      expect(banner()).toBeNull();
      await act(async () => views.openFunction('run/flow'));
      await settle();
      expect([at() === 'Flow', Boolean(banner())]).toEqual([false, true]);
    });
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
    expect(banner?.textContent).toContain('a run that uses them is refused');
    await click(banner?.querySelector('button') ?? null);
    expect(clicked).toBe(true);
  });
});
