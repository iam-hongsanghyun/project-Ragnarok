/** Ragnarok inside a frame of another app: the host names a view, the open view and the area follow. */
import React, { act } from 'react';
import { afterEach, beforeEach, expect, it } from '@jest/globals';
import { SETTINGS_DEFAULTS } from 'lib/constants';
import { click, mount, settle, stubFetch, type Mounted } from 'shared/testing/dom';
import { AreaMenus } from './MenuBar';
import { useViews } from './useViews';

function Bar() {
  const { tab, setTab, viewGroups } = useViews({ settings: SETTINGS_DEFAULTS });
  return <AreaMenus areas={viewGroups.areas} tab={tab} onTabChange={setTab} validateResult={null} pluginCount={0} />;
}

const host = {} as Window;
const parent = Object.getOwnPropertyDescriptor(window, 'parent')!;
let m: Mounted;
beforeEach(() => {
  window.localStorage.clear();
  stubFetch(() => ({ json: { modules: [] } }));
  Object.defineProperty(window, 'parent', { value: host, configurable: true });
});
afterEach(async () => { await m.unmount(); Object.defineProperty(window, 'parent', parent); });

const ask = async (data: unknown, source: unknown = host, origin = window.location.origin) => {
  const event = Object.assign(new Event('message'), { data, source, origin });
  await act(async () => { window.dispatchEvent(event); });
  await settle();
};
const active = () => document.querySelector('[role="menubar"] [aria-current="true"]')?.textContent ?? null;

it('opens the view the host asks for, also while a menu is open, and nothing a stranger asks for', async () => {
  m = await mount(<Bar />);
  await settle();
  expect(active()).toBeNull();
  await ask({ type: 'ragnarok:show', tab: 'Model', view: 'Map' });
  expect(active()).toBe('Model: Model');
  expect(window.localStorage.getItem('ui:model-subtab')).toBe('"Map"');
  await click(document.querySelector('[data-tour="area-setup"]'));
  await ask({ type: 'ragnarok:show', tab: 'Siting' });
  expect(active()).toBe('Risk & Siting: Siting');
  await ask({ type: 'ragnarok:show', tab: 'History' }, {});
  await ask({ type: 'ragnarok:show', tab: 'History' }, host, 'https://elsewhere.example');
  await ask({ type: 'ragnarok:show', tab: 'NoSuchView' });
  expect(active()).toBe('Risk & Siting: Siting');
});

it('leads the actor market to the switch of the Chain tab, or to its own tab without that module', async () => {
  let shown = '';
  const Tab = ({ csv }: { csv: string }) => { shown = useViews({ settings: { ...SETTINGS_DEFAULTS, enabledModules: csv } }).tab; return null; };
  window.localStorage.setItem('ui:app:tab', '"MarketSim"');
  m = await mount(<Tab csv="MarketSim" />);
  await settle();
  expect(shown).toBe('MarketSim');
  await m.unmount();
  m = await mount(<Tab csv="Chain,MarketSim" />);
  await settle();
  expect(shown).toBe('Chain');
  expect(window.localStorage.getItem('ragnarok:market:mode')).toBe('"simulation"');
});
