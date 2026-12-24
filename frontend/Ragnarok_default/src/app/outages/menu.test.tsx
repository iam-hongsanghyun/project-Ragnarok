/** The Outages entry of a part opens the screen of that part. */
import React from 'react';
import { afterEach, expect, it } from '@jest/globals';
import { mount, settle, stubFetch, type Mounted } from 'app/testing/dom';
import type { SectionProps } from 'app/shell/tabs/sectionProps';
import { isView, type FunctionMenu } from 'app/shell/tabs/types';
import { menu as network } from 'component/network/outages/menu';
import { menu as generation } from 'component/generation/outages/menu';
import { menu as renewables } from 'component/renewables/outages/menu';
import { menu as storage } from 'component/storage/outages/menu';

let view: Mounted;
afterEach(async () => { await view.unmount(); });
const idle = async () => undefined;

const CASES: [string, FunctionMenu, string][] = [
  ['network', network, 'Outages of the network'],
  ['generation', generation, 'Outages and maintenance of generation'],
  ['renewables', renewables, 'Maintenance of wind and solar'],
  ['storage', storage, 'Outages and maintenance of storage'],
];

it.each(CASES)('%s asks for its own assets', async (part, menu, title) => {
  const calls = stubFetch(() => ({ json: { parts: [{ part, note: '', assets: [], settings: [] }] } }));
  const item = menu.items[0];
  if (isView(item)) throw new Error('a section is expected');
  view = await mount(<>{item.render({ onSessionSync: idle, onSessionReload: idle } as unknown as SectionProps)}</>);
  await settle();
  await settle();
  expect(view.container.textContent).toContain(title);
  expect(calls.map((c) => new URL(c.url, 'http://x').searchParams.get('part'))).toEqual([part]);
});

it('Generation keeps Relax maintenance after its outages', async () => {
  view = await mount(<></>);
  expect(generation.items.map(({ id }) => id)).toEqual(['generationOutages', 'relaxMaintenance']);
});
