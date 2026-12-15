import React from 'react';
import { afterEach, beforeEach, expect, jest, test } from '@jest/globals';
import { EngineSection } from './Engine';
import { click, mount, type Mounted } from '../../shared/testing/dom';

const market = {
  RAGNAROK_MarketRules: [{ rule: 'offer_at_cost', values: null, source: "assumed: Ragnarok's default" }],
  RAGNAROK_MarketParameters: [{ name: 'price_cap', value: 3000, unit: 'currency/MWh', source: "assumed: Ragnarok's default" }],
};

let mounted: Mounted | null = null;
const calls: string[] = [];

beforeEach(() => {
  calls.length = 0;
  global.fetch = jest.fn(async (url: unknown) => {
    calls.push(String(url));
    const body = String(url).includes('/api/optimise/options')
      ? { backends: [{ name: 'pypsa', label: 'PyPSA' }, { name: 'mago', label: 'mago (agent-based)' }] }
      : { sheets: market };
    return { ok: true, status: 200, json: async () => body, text: async () => '' } as Response;
  }) as unknown as typeof fetch;
});

afterEach(async () => { await mounted?.unmount(); mounted = null; });

function Harness() {
  const [backend, setBackend] = React.useState('pypsa');
  return (
    <EngineSection
      backend={backend}
      onBackendChange={setBackend}
      onSessionSync={async () => { calls.push('sync'); }}
      onWorkbookChanged={() => { calls.push('reload'); }}
    />
  );
}

test('choosing mago writes the market into the project and shows each row with its source', async () => {
  mounted = await mount(<Harness />);
  const host = mounted.container;
  expect(calls.some((c) => c.includes('/api/session/market'))).toBe(false);
  const button = Array.from(host.querySelectorAll('button')).find((b) => b.textContent === 'mago (agent-based)')!;
  await click(button);
  const order = calls.filter((c) => c === 'sync' || c === 'reload' || c.includes('/api/session/market'));
  expect(order.map((c) => (c.includes('market') ? 'market' : c))).toEqual(['sync', 'market', 'reload']);
  expect(host.textContent).toContain('price_cap');
  expect(host.textContent).toContain('3000');
  expect(host.textContent).toContain('assumed');
});
