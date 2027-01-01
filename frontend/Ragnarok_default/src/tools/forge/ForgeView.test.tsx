/** Each tool shows its own panel alone, in the rail of the Forge or on the page of the part it belongs to. */
import React from 'react';
import { afterEach, describe, expect, it, jest } from '@jest/globals';
import { ForgeView } from './ForgeView';
import { type Operation } from 'app/shell/tabs/forgeTools';
import { MOVED_TOOLS } from 'app/shell/tabs/movedTools';
import { button, click, mount, type Mounted } from 'app/testing/dom';

let mounted: Mounted | null = null;
afterEach(async () => { await mounted?.unmount(); mounted = null; window.localStorage.clear(); });

const model = {
  buses: [{ name: 'a', x: 1, y: 1 }, { name: 'b', x: 2, y: 1 }, { name: 'c', x: 3, y: 1 }],
  generators: [{ name: 'g', bus: 'a', carrier: 'gas', p_nom: 10.4, x: 1, y: 1 }],
  lines: [{ name: 'l', bus0: 'a', bus1: 'b', s_nom: 5 }],
};
const size = (buses: number) => ({ buses, lines: 1, transformers: 0, links: 0, generators: 1, loads: 0, storageUnits: 0 });
const reduced = { model: { buses: [{ name: 'a' }] }, busmap: { a: 'a', b: 'a', c: 'a' }, method: 'modularity', before: size(3), after: size(1) };

const show = async (tool?: Operation) => {
  mounted = await mount(
    <ForgeView currencySymbol="$" tool={tool} model={model as never} onApplySheets={jest.fn()} onClusterPreview={async () => reduced as never} />,
  );
  return mounted.container;
};
const pick = async (root: HTMLElement, tool: string) => { await click(root.querySelector(`[data-forge-op="${tool}"]`) as HTMLElement); };
const shown = (root: HTMLElement) => Array.from(root.querySelectorAll('.forge-section h3, .view-empty p')).map((e) => e.textContent);

describe('ForgeView', () => {
  it.each([
    ['round', 'Round / Ceiling / Floor'],
    ['snap', 'Snap to nearest bus'],
    ['renewable', 'Attach renewable profiles'],
    ['cluster', 'Reduce / cluster network'],
    ['retarget', 'Retarget snapshot window'],
    ['temporalCluster', 'Temporal clustering needs a live backend session.'],
    ['sliceNetwork', 'Slicing needs a live backend session.'],
    ['mergeNetwork', 'Merging needs a live backend session.'],
    ['writeSample', 'Writing a sample needs a live backend session.'],
    ['seasonalRating', 'Seasonal line ratings need a live backend session.'],
  ])('%s shows its panel alone', async (tool, title) => {
    const root = await show(tool in MOVED_TOOLS ? tool as Operation : undefined);
    if (!(tool in MOVED_TOOLS)) await pick(root, tool);
    expect(shown(root)).toEqual([title]);
    expect(root.querySelector('[data-forge-op]') === null).toBe(tool in MOVED_TOOLS);
  });

  it('lists in its rail only the tools no part owns, also when the project had another one open', async () => {
    window.localStorage.setItem('ui:forge-operation', '"cluster"');
    const root = await show();
    expect(Array.from(root.querySelectorAll('[data-forge-op]')).map((b) => b.getAttribute('data-forge-op'))).toEqual(['round', 'adjust', 'capacityTarget']);
    expect(shown(root)).toEqual(['Round / Ceiling / Floor']);
  });

  it('keeps a preview while the other tool of the same page is looked at', async () => {
    const page = (tool: Operation) => <ForgeView currencySymbol="$" tool={tool} model={model as never} onApplySheets={jest.fn()} onClusterPreview={async () => reduced as never} />;
    window.localStorage.setItem('ui:forge:cluster-n', '1');
    mounted = await mount(page('cluster'));
    const root = mounted.container;
    await click(button(root, 'Preview reduction') as HTMLElement);
    expect(root.textContent).toContain('Reduced 3 → 1 buses');
    await mounted.rerender(page('sliceNetwork'));
    expect(root.textContent).not.toContain('Reduced 3 → 1 buses');
    await mounted.rerender(page('cluster'));
    expect(root.textContent).toContain('Reduced 3 → 1 buses');
  });

  it('rounds in the session, not in the browser', async () => {
    window.localStorage.setItem('ui:forge-decimals', '1');
    const calls: string[] = [];
    const before = globalThis.fetch;
    globalThis.fetch = (async (url: string, init?: { body?: string }) => {
      if (url.endsWith('/api/forge/round')) calls.push(init?.body ?? '');
      return { ok: true, status: 200, json: async () => ({ changed: 1, findings: [] }) };
    }) as never;
    try {
      const step = (name: string) => async () => { calls.push(name); };
      mounted = await mount(
        <ForgeView currencySymbol="$" model={{ generators: model.generators } as never} onApplySheets={jest.fn()} onSessionSync={step('sync')} onSessionReload={step('reload')} />,
      );
      const root = mounted.container;
      const box = Array.from(root.querySelectorAll('.forge-check')).find((l) => l.textContent === 'p_nom')?.querySelector('input');
      await click(box as HTMLElement);
      calls.length = 0; // the model check has read the session
      await click(button(root, 'Apply') as HTMLElement);
      expect([calls[0], calls[2]]).toEqual(['sync', 'reload']);
      expect(JSON.parse(calls[1])).toMatchObject({ sheet: 'generators', columns: ['p_nom'], op: 'round', apply: true });
      expect(root.textContent).toContain('changed 1 cell');
    } finally {
      globalThis.fetch = before;
    }
  });

  it('does not round before the decimals are given', async () => {
    const root = await show();
    await click(Array.from(root.querySelectorAll('.forge-check')).find((l) => l.textContent === 'x')?.querySelector('input') as HTMLElement);
    expect(root.textContent).toContain('Not given: decimals.');
    expect((button(root, 'Apply') as HTMLButtonElement).disabled).toBe(true);
  });

  it.each([
    ['evDemand', 'Not given: fleet size; kWh per vehicle and day; home-charging share.'],
    ['driverForecast', 'Not given: from year; to year.'],
    ['forecast', 'Not given: from year; to year; method.'],
    ['retarget', 'Not given: start; end; step (hours); how to fill a longer window.'],
    ['hydroInflow', 'Not given: hydro carriers; first day; last day; target capacity factor.'],
    ['renewable', 'Not given: weather source; first day; last day; solar or wind carriers.'],
  ])('%s names what is not given', async (tool, message) => {
    expect((await show(tool as Operation)).textContent).toContain(message);
  });

  it.each([
    ['evDemand', { 'ev-fleet': 100, 'ev-kwh': 7, 'ev-home': 0.5, 'ev-home-profile': '1, 2' }, 'Not given: charging at home by hour; charging at work by hour.'],
    ['evDemand', { 'ev-fleet': 100, 'ev-kwh': 7, 'ev-home': 1 }, 'Not given: charging at home by hour.'],
    ['driverForecast', { 'demand-heat': 5, 'demand-ev': 3 }, 'heat by hour; heat by month; EV charging by hour.'],
    ['forecast', { 'forecast-method': 'arima' }, 'ARIMA order.'],
  ])('%s asks for a shape only where it is used', async (tool, given, message) => {
    for (const [key, value] of Object.entries(given)) window.localStorage.setItem(`ui:forge:${key}`, JSON.stringify(value));
    expect((await show(tool as Operation)).textContent).toContain(message);
  });

  describe('the carriers and the UTC offset of the weather profiles', () => {
    const fleet = {
      buses: [{ name: 'a', x: 127, y: 37 }],
      generators: [{ name: 'g1', bus: 'a', carrier: 'solar' }, { name: 'g2', bus: 'a', carrier: 'onwind' }, { name: 'g3', bus: 'a', carrier: 'roof' }],
      storage_units: [{ name: 's', bus: 'a', carrier: 'hydro' }],
    };
    const attach = jest.fn(async (_request: unknown) => ({ attached: ['g1'], skipped: [], sites: 1, notes: [] }));
    const open = async (tool: Operation, sheets: object = fleet) => {
      mounted = await mount(<ForgeView currencySymbol="$" tool={tool} model={sheets as never} onApplySheets={jest.fn()} onAttachRenewableProfiles={attach as never} />);
      return mounted.container;
    };
    const stored = (key: string) => JSON.parse(window.localStorage.getItem(key) ?? 'null');

    const window2019 = () => {
      for (const [key, value] of Object.entries({ 'renew-source': 'pvgis', 'renew-from': '2019-01-01', 'renew-to': '2019-01-02', 'wind-cut-in': 3, 'wind-rated': 12, 'wind-cut-out': 25 })) {
        window.localStorage.setItem(`ui:forge:${key}`, JSON.stringify(value));
      }
    };

    it('uses the suggestion of the names only when the user takes it', async () => {
      window2019();
      const root = await open('renewable');
      expect(root.textContent).toContain('The names suggest: solar.');
      expect((button(root, /^Attach to 0/) as HTMLButtonElement).disabled).toBe(true);
      await click(button(root, 'Use the suggestion') as HTMLElement);
      await click(button(root, 'Use the suggestion') as HTMLElement);
      expect([stored('ui:forge:solar-carriers'), stored('ui:forge:wind-carriers')]).toEqual([['solar'], ['onwind']]);
      await click(button(root, /^Attach to 2/) as HTMLElement);
      expect(attach.mock.calls[0][0]).toMatchObject({
        solarCarriers: ['solar'], windCarriers: ['onwind'], utcOffset: 0, performanceRatio: 1, source: 'pvgis',
        turbine: { hubHeight: null, windShear: null, cutIn: 3, ratedSpeed: 12, cutOut: 25 },
      });
    });

    it('keeps the pick of the user when it opens again and when the model changes', async () => {
      window2019();
      window.localStorage.setItem('ui:forge:solar-carriers', '["roof"]');
      window.localStorage.setItem('ui:forge:wind-carriers', '[]');
      window.localStorage.setItem('ui:forge:renew-offset', '9');
      window.localStorage.setItem('ui:forge:hydro-carriers', '[]');
      attach.mockClear();
      const root = await open('renewable');
      await mounted?.rerender(
        <ForgeView currencySymbol="$" tool="renewable" model={{ ...fleet, generators: [...fleet.generators, { name: 'g4', bus: 'a', carrier: 'pv' }] } as never}
          onApplySheets={jest.fn()} onAttachRenewableProfiles={attach as never} />,
      );
      expect(root.textContent).toContain('The names suggest: pv, solar.');
      await click(button(root, /^Attach to 1/) as HTMLElement);
      expect(attach.mock.calls[0][0]).toMatchObject({ solarCarriers: ['roof'], windCarriers: [], utcOffset: 9 });
      expect(stored('ui:forge:hydro-carriers')).toEqual([]);
      await click(button(root, 'Use the suggestion') as HTMLElement);
      expect(stored('ui:forge:solar-carriers')).toEqual(['pv', 'solar']);
    });
  });
});
