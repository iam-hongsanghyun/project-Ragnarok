import React, { act, useState } from 'react';
import { afterEach, beforeEach, expect, jest, test } from '@jest/globals';
import { mount, type Mounted } from 'app/testing/dom';
import { RetirementConfig } from 'app/types';
import { GenerationRetirement } from 'component/generation/retirement/GenerationRetirement';
import { StorageRetirement } from 'component/storage/retirement/StorageRetirement';

let host: HTMLElement;
let mounted: Mounted;
const asked: { part: string; retirementConfig: RetirementConfig }[] = [];

beforeEach(() => {
  asked.length = 0;
  global.fetch = jest.fn((_url: unknown, init?: RequestInit) => {
    const body = JSON.parse(String(init?.body));
    asked.push(body);
    return Promise.resolve({ ok: true, json: () => Promise.resolve({
      parts: [{ id: body.part, label: body.part, carriers: '', count: 1, mw: 10, mayRetireMw: 0 }], note: 'A note.',
      units: [{ part: body.part, component: 'storage_units', name: 'cell', carrier: 'battery', mw: 10, buildYear: null, lifetime: null, endYear: null, thereInYear: null,
        fixedCostPerMwYear: null, costColumn: null, canRetire: null, mayRetire: false, reason: 'no cost is stated' }],
    }) });
  }) as unknown as typeof fetch;
});
afterEach(() => mounted.unmount());

const show = async (element: React.ReactElement) => { mounted = await mount(element); host = mounted.container; };

const click = async (text: string) => {
  const button = Array.from(host.querySelectorAll('button')).find((b) => b.textContent === text)!;
  await act(async () => { button.click(); });
};

test('a part changes its own values only, and can go back to the common one', async () => {
  let last: RetirementConfig = { enabled: true, units: 'all', rules: [], wholeUnits: false };
  function Page() {
    const [config, setConfig] = useState(last);
    last = config;
    return <StorageRetirement retirementConfig={config} onRetirementConfigChange={setConfig} />;
  }
  await show(<Page />);
  expect(host.textContent).toContain('no: no cost is stated');
  await click('Off');
  expect(last).toEqual({ enabled: true, units: 'all', rules: [], wholeUnits: false, parts: { storage: { enabled: false } } });
  expect(asked[asked.length - 1]).toMatchObject({ part: 'storage', retirementConfig: last });
  await click('Common (on)');
  expect(last).toEqual({ enabled: true, units: 'all', rules: [], wholeUnits: false });
  await click('Selected');
  await click('Add rule');
  expect(last.parts).toEqual({ storage: { units: 'selected', rules: [{ component: 'storage_units', column: 'carrier', values: [] }] } });
});

test('a rule of a part offers its own sheets only', async () => {
  const config: RetirementConfig = { enabled: true, units: 'selected', rules: [], wholeUnits: false, parts: { generation: { rules: [{ component: 'links', column: 'carrier', values: ['gas'] }] } } };
  await show(<GenerationRetirement retirementConfig={config} onRetirementConfigChange={() => undefined} />);
  expect(Array.from(host.querySelectorAll('select')[0].options).map((o) => o.value)).toEqual(['generators', 'links', 'processes']);
});
