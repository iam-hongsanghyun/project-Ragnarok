/** The switch of the Chain tab: absent without the market module, kept in the project, and changed by an agent while the tab is open. */
import React, { act } from 'react';
import { afterEach, beforeEach, expect, it } from '@jest/globals';
import { APP_STATE_LIVE_EVENT, isProjectKey } from 'features/core/settings/logic/appState';
import { button, click, mount, type Mounted } from 'shared/testing/dom';
import { ChainTab } from './ChainTab';
import { MODE_KEY } from './mode';

let m: Mounted;
beforeEach(() => window.localStorage.clear());
afterEach(async () => { await m.unmount(); });

const tab = (market: boolean) => (
  <ChainTab optimisation={(s) => <div>{s}the chain</div>} simulation={market && ((s) => <div>{s}the market</div>)} />
);
const text = () => m.container.textContent;

it('is the chain alone without the market module, whatever was chosen before', async () => {
  window.localStorage.setItem(MODE_KEY, '"simulation"');
  m = await mount(tab(false));
  expect(text()).toBe('the chain');
});

it('switches between the two, and the choice is a project setting', async () => {
  m = await mount(tab(true));
  expect(text()).toBe('OptimisationSimulationthe chain');
  await click(button(m.container, 'Simulation'));
  expect(text()).toContain('the market');
  expect(text()).not.toContain('the chain');
  expect(m.container.querySelector('[aria-checked="true"]')?.textContent).toBe('Simulation');
  expect(window.localStorage.getItem(MODE_KEY)).toBe('"simulation"');
  expect(isProjectKey(MODE_KEY)).toBe(true);
});

it('follows a change that comes from outside', async () => {
  m = await mount(tab(true));
  window.localStorage.setItem(MODE_KEY, '"simulation"');
  await act(async () => { window.dispatchEvent(new CustomEvent(APP_STATE_LIVE_EVENT, { detail: [MODE_KEY] })); });
  expect(text()).toContain('the market');
});
