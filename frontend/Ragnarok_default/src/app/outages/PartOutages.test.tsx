/** Each part shows only its own assets, sends only the cells that changed, and keeps the dates of the others. */
import React from 'react';
import { afterEach, describe, expect, it, jest } from '@jest/globals';
import { button, click, mount, setValue, settle, stubFetch, type Mounted } from 'app/testing/dom';
import { NetworkOutages } from 'component/network/outages/NetworkOutages';
import { GenerationOutages } from 'component/generation/outages/GenerationOutages';
import { RenewablesOutages } from 'component/renewables/outages/RenewablesOutages';
import { StorageOutages } from 'component/storage/outages/StorageOutages';

const RATE = ['forced_outage_rate'];
const asset = (component: string, name: string, columns: string[], fails: string) => ({ component, name, carrier: null, fails, columns, values: {}, schedule: [] });
const ASSETS: Record<string, unknown[]> = {
  network: [asset('lines', 'line 1', [], 'never')],
  generation: [{ ...asset('generators', 'gas', [...RATE, 'maintainable'], 'default'), values: { forced_outage_rate: 0.1 }, schedule: [{ component: 'generators', name: 'gas', start: '2030-01-01', end: '2030-01-02' }] }],
  renewables: [asset('generators', 'wind', ['maintainable'], 'never')],
  storage: [asset('storage_units', 'battery', [], 'never')],
};
const reply = (url: string, body: Record<string, unknown>) => {
  const part = String(body.part ?? new URL(url, 'http://x').searchParams.get('part'));
  return { json: { parts: [{ part, note: `note of ${part}`, assets: ASSETS[part], settings: [{ key: 'zeroRunHours', label: 'Zero run', value: 24, unit: 'h' }] }] } };
};
const idle = async () => {};

const fetchBefore = globalThis.fetch;
let mounted: Mounted | null = null;
afterEach(async () => { await mounted?.unmount(); mounted = null; globalThis.fetch = fetchBefore; });
const show = async (element: React.ReactElement) => { mounted = await mount(element); await settle(); await settle(); return mounted.container; };

describe('outages by part', () => {
  const cases: Array<[string, typeof NetworkOutages, string]> = [
    ['network', NetworkOutages, 'line 1'], ['generation', GenerationOutages, 'gas'], ['renewables', RenewablesOutages, 'wind'], ['storage', StorageOutages, 'battery'],
  ];
  it.each(cases)('%s asks for its own assets and shows them', async (part, Section, name) => {
    const calls = stubFetch(reply);
    const root = await show(<Section onSessionSync={idle} onSessionReload={idle} />);
    expect(calls.map((c) => new URL(c.url, 'http://x').searchParams.get('part'))).toEqual([part]);
    expect(Array.from(root.querySelectorAll('tbody strong')).map((n) => n.textContent)).toEqual([name]);
    expect(root.textContent).toContain(`note of ${part}`);
  });

  it('gives a line nothing to set', async () => {
    stubFetch(reply);
    const root = await show(<NetworkOutages onSessionSync={idle} onSessionReload={idle} />);
    expect(root.querySelectorAll('input, select').length).toBe(0);
  });

  it('saves only the changed cell and the dates of its part, then reloads the model', async () => {
    const calls = stubFetch(reply);
    const reload = jest.fn(idle);
    const root = await show(<GenerationOutages onSessionSync={idle} onSessionReload={reload} />);
    const rate = () => root.querySelector<HTMLInputElement>('[aria-label="gas: Outage rate"]');
    expect(rate()?.value).toBe('0.1');
    expect(button(root, 'Save outages')).toBeNull();
    await setValue(rate(), '0.2');
    await click(button(root, 'Save outages'));
    await settle();
    expect(calls[1].body).toMatchObject({ part: 'generation', rows: [{ component: 'generators', name: 'gas', forced_outage_rate: '0.2' }] });
    expect(reload).toHaveBeenCalledTimes(1);
    await settle();
    await setValue(root.querySelector('[aria-label="Dates 1: Last day"]'), '2030-01-03');
    await click(button(root, 'Save dates'));
    await settle();
    const sent = calls.find((c) => c.url.includes('/api/chain/maintenance'));
    expect(sent?.body).toMatchObject({ part: 'generation', schedule: [{ name: 'gas', end: '2030-01-03' }] });
  });

  it('shows what the backend refuses', async () => {
    stubFetch(() => ({ status: 400, json: { detail: 'Outages: no model' } }));
    const root = await show(<StorageOutages onSessionSync={idle} onSessionReload={idle} />);
    expect(root.querySelector('[role="alert"]')?.textContent).toBe('Outages: no model');
  });
});
