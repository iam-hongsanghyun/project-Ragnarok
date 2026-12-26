/** The Retirement entry of a part opens the screen of that part, not one of everything. */
import React, { act } from 'react';
import { afterEach, expect, it, jest } from '@jest/globals';
import { mount, settle, type Mounted } from 'app/testing/dom';
import type { SectionProps } from 'app/shell/tabs/sectionProps';
import { isView, type FunctionMenu } from 'app/shell/tabs/types';
import { defaultRetirementConfig } from 'app/retirement/logic/config';
import { menu as generation } from 'component/generation/retirement/menu';
import { menu as renewables } from 'component/renewables/retirement/menu';
import { menu as storage } from 'component/storage/retirement/menu';

let view: Mounted;
afterEach(async () => { await view.unmount(); });

const CASES: [string, FunctionMenu, string][] = [
  ['generation', generation, 'Retirement of power plants'],
  ['renewables', renewables, 'Retirement of wind and solar'],
  ['storage', storage, 'Retirement of storage'],
];

it.each(CASES)('%s asks for its own units and still holds the common values', async (part, menu, title) => {
  const asked: string[] = [];
  global.fetch = jest.fn((_url: unknown, init?: RequestInit) => {
    asked.push(JSON.parse(String(init?.body)).part);
    return Promise.resolve({ ok: true, json: () => Promise.resolve({ parts: [{ id: part, label: part, carriers: '', count: 0, mw: 0, mayRetireMw: 0 }], note: '', units: [] }) });
  }) as unknown as typeof fetch;
  const item = menu.items[0];
  if (isView(item)) throw new Error('a section is expected');
  const props = { retirementConfig: defaultRetirementConfig(), onRetirementConfigChange: () => undefined } as unknown as SectionProps;
  view = await mount(<>{item.render(props)}</>);
  await act(async () => { await settle(); });
  expect(Array.from(view.container.querySelectorAll('h3')).map((h) => h.textContent)).toEqual([title, 'Economic retirement']);
  expect(new Set(asked)).toEqual(new Set([part]));
});
