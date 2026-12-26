/** The Expansion entry of a part opens the screen of that part. */
import React from 'react';
import { afterEach, beforeEach, expect, it, jest } from '@jest/globals';
import { mount, settle, stubFetch, type Mounted } from 'app/testing/dom';
import type { SectionProps } from 'app/shell/tabs/sectionProps';
import { isView, type FunctionMenu, type MenuItem } from 'app/shell/tabs/types';
import { menu as network } from 'component/network/expansion/menu';
import { menu as generation } from 'component/generation/expansion/menu';
import { menu as renewables } from 'component/renewables/expansion/menu';
import { menu as storage } from 'component/storage/expansion/menu';

let view: Mounted;
beforeEach(() => localStorage.clear());
afterEach(async () => { await view.unmount(); });

const CASES: [string, FunctionMenu, string, string][] = [
  ['network', network, 'networkExpansion', 'Expansion of the network'],
  ['generation', generation, 'generationExpansion', 'Expansion of power plants'],
  ['renewables', renewables, 'renewablesExpansion', 'Expansion of wind and solar'],
  ['storage', storage, 'storageExpansion', 'Expansion of storage'],
];

it.each(CASES)('%s asks for its own room', async (part, menu, id, title) => {
  const calls = stubFetch(() => ({ json: { year: null, parts: [], notes: [], lines: [], candidates: [], projects: [], limits: [], limitCarriers: [], growth: [], rows: [], carriers: [], buses: [], regions: [], region_hint: null } }));
  const item = menu.items.find((i: MenuItem) => i.id === id)!;
  if (isView(item)) throw new Error('a section is expected');
  const props = { model: {}, pathwayConfig: { enabled: false }, onUpdateRow: jest.fn(), market: { model: {}, onEdit: async () => undefined } } as unknown as SectionProps;
  view = await mount(<>{item.render(props)}</>);
  await settle();
  await settle();
  expect(view.container.querySelector('h3')?.textContent).toBe(title);
  expect(calls.filter((c) => c.url.endsWith('/api/expansion/room')).map((c) => (c.body as { part: string }).part)).toEqual([part]);
});

it('Network keeps the solve in rounds beside its lines', async () => {
  view = await mount(<></>);
  expect(network.items.map(({ id }) => id)).toEqual(['iterativeExpansion', 'networkExpansion']);
});
