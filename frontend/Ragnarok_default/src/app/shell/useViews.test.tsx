/** The open view: old tabs of projects and links, sections opened from anywhere, and what a host around the app asks for. */
import React, { act } from 'react';
import { afterEach, beforeEach, describe, expect, it, jest } from '@jest/globals';
import { APP_STATE_LIVE_EVENT } from 'app/project_settings/logic/appState';
import { click, mount, settle, stubFetch, type Mounted } from 'app/testing/dom';
import { FunctionPage } from './FunctionPage';
import { GroupMenus } from './MenuBar';
import type { AppParts } from './tabs/appParts';
import { FUNCTIONS } from './tabs/registry';
import { isView } from './tabs/types';
import { useViews, type Views } from './useViews';

jest.mock('app/charts/echarts/useEChart', () => ({ useEChart: () => ({ current: null }) }));

let views: Views;
function Bar() {
  views = useViews();
  return <GroupMenus groups={views.viewGroups.groups} tab={views.tab} onOpen={views.openEntry} validateResult={null} pluginCount={0} />;
}
/** The page; a whole view says only which one it is. */
FUNCTIONS.forEach((f) => f.items.forEach((i) => { if (isView(i)) i.view = () => <output>{i.tab}</output>; }));
function Page() {
  views = useViews();
  return <FunctionPage app={{ views, sections: {} } as AppParts} />;
}

const host = {} as Window;
const parent = Object.getOwnPropertyDescriptor(window, 'parent')!;
let m: Mounted;
beforeEach(() => {
  window.localStorage.clear();
  window.history.replaceState(null, '', '/');
  stubFetch(() => ({ json: { modules: [] } }));
});
afterEach(async () => { await m.unmount(); Object.defineProperty(window, 'parent', parent); window.history.replaceState(null, '', '/'); });

const active = () => document.querySelector('[role="menubar"] [aria-current="true"]')?.textContent ?? null;
const kept = (key: string) => JSON.parse(window.localStorage.getItem(key) ?? 'null');
const keep = (key: string, value: unknown) => window.localStorage.setItem(key, JSON.stringify(value));
const show = async (node = <Bar />) => { m = await mount(node); await settle(); };

describe('an old tab', () => {
  it('of a saved project opens the section that was open, and the project keeps the new place', async () => {
    keep('ui:app:tab', 'Market');
    keep('ui:market-section', 'pollutants');
    await show();
    expect(active()).toBe('Market: Policy → Carbon');
    expect([kept('ui:app:tab'), kept('ui:menu:policy/carbon')]).toEqual(['policy/carbon', 'pollutants']);
  });

  it('of a saved project on the Log page of a part opens File, Log with that part, and the project keeps it', async () => {
    keep('ui:app:tab', 'policy/log');
    keep('ui:menu:policy/log', 'policyLog');
    await show();
    expect(active()).toBe('File: Log');
    expect([kept('ui:app:tab'), kept('ui:log:part')]).toEqual(['file/log', 'policy']);
  });

  it('in a link opens its place and wins over the project', async () => {
    keep('ui:app:tab', 'Build');
    window.history.replaceState(null, '', '/?view=postanalysis');
    await show();
    expect(active()).toBe('Results: Analysis → Company');
  });

  it('that an agent writes while the app is open is followed, and an unknown one goes to Welcome', async () => {
    await show();
    keep('ui:settings-section', 'solver');
    keep('ui:app:tab', 'Settings');
    await act(async () => { window.dispatchEvent(new CustomEvent(APP_STATE_LIVE_EVENT, { detail: ['ui:app:tab'] })); });
    await settle();
    expect(active()).toBe('Run: Queue');
    await act(async () => views.setTab('NoSuchView'));
    await settle();
    expect(views.tab).toBe('Welcome');
  });
});

describe('sections and items', () => {
  it('open by their id, in the part that is named when several show them', async () => {
    await show();
    await act(async () => views.openItem('rolling'));
    expect([views.tab, kept('ui:menu:structure/horizon')]).toEqual(['structure/horizon', 'rolling']);
    await act(async () => views.openItem('retirement', 'storage/retirement'));
    expect(active()).toBe('Component: Storage → Retirement');
    await act(async () => views.openItem('demand/p2x/composites'));
    expect(active()).toBe('Component: Demand → Power-to-X');
    await act(async () => views.openFunction('policy/support'));
    expect(active()).toBe('Market: Policy → Support');
  });

  it('are listed on the page of a function, whole views too, and the open one is marked', async () => {
    keep('ui:app:tab', 'generation/plants/composites');
    await show(<Page />);
    const open = () => document.querySelector('[data-settings-section][aria-current="page"]')?.getAttribute('data-settings-section');
    expect(Array.from(document.querySelectorAll('[data-settings-section]')).map((b) => b.getAttribute('data-settings-section'))).toEqual(['generation/plants/composites', 'ramp', 'cofiring']);
    expect([open(), document.querySelector('output')?.textContent]).toEqual(['generation/plants/composites', 'generation/plants/composites']);
    await act(async () => views.setTab('Analytics')); // one whole view: no list around it
    expect(document.querySelector('[data-settings-section]')).toBeNull();
    expect(document.querySelector('output')?.textContent).toBe('Analytics');
  });
});

describe('inside a frame of another app', () => {
  beforeEach(() => { Object.defineProperty(window, 'parent', { value: host, configurable: true }); });
  const ask = async (data: unknown, source: unknown = host, origin = window.location.origin) => {
    const event = Object.assign(new Event('message'), { data, source, origin });
    await act(async () => { window.dispatchEvent(event); });
    await settle();
  };

  it('opens the view the host asks for, also while a menu is open, and nothing a stranger asks for', async () => {
    await show();
    expect(active()).toBeNull();
    await ask({ type: 'ragnarok:show', tab: 'Model', view: 'Map' });
    expect(active()).toMatch(/^Model: /);
    expect(kept('ui:model-subtab')).toBe('Map');
    await click(document.querySelector('[data-tour="area-component"]'));
    await ask({ type: 'ragnarok:show', tab: 'Siting' });
    expect(active()).toBe('Component: Renewables → Siting');
    await ask({ type: 'ragnarok:show', tab: 'History' }, {});
    await ask({ type: 'ragnarok:show', tab: 'History' }, host, 'https://elsewhere.example');
    await ask({ type: 'ragnarok:show', tab: 'NoSuchView' });
    expect(active()).toBe('Component: Renewables → Siting');
    await ask({ type: 'ragnarok:show', tab: 'Market' });
    expect(active()).toMatch(/^Market: Market → Fuel/);
  });
});
