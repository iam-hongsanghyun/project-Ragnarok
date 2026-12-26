/** The Pollutants section (edit, save, refusal) and the results card. */
import React from 'react';
import { afterEach, describe, expect, it, jest } from '@jest/globals';
import { previewPollutants, savePollutantRules } from 'market/policy/carbon/emissions/api';
import { PollutantsCard } from 'market/policy/carbon/emissions/cards/PollutantsCard';
import { PollutantsSection, rulesOf } from 'market/policy/carbon/emissions/sections/Pollutants';
import type { PollutantResults, WorkbookModel } from 'app/types';
import { button, click, mount, setValue, type Mounted } from 'app/testing/dom';

jest.mock('market/policy/carbon/emissions/api');
const mockSave = jest.mocked(savePollutantRules);
const mockPreview = jest.mocked(previewPollutants);

const MODEL = {
  carriers: [{ name: 'coal' }], generators: [{ name: 'c1', carrier: 'coal' }],
  RAGNAROK_Pollutants: [{ name: 'SOx', price: 100 }],
  RAGNAROK_EmissionFactors: [{ pollutant: 'SOx', carrier: 'coal', factor: 2, unit: 'kg/MWh_fuel' }],
} as unknown as WorkbookModel;

let mounted: Mounted | null = null;
afterEach(async () => { await mounted?.unmount(); mounted = null; jest.resetAllMocks(); });
const field = (label: string) => mounted!.container.querySelector<HTMLInputElement>(`[aria-label="${label}"]`);

describe('PollutantsSection', () => {
  it('shows the rows of the project and saves the changed sheets between a push and a reload of the model', async () => {
    const calls: string[] = [];
    mockSave.mockImplementation(async (rules) => { calls.push('save'); return { ...rules, sheetsWritten: [] }; });
    mounted = await mount(<PollutantsSection model={MODEL} onSessionSync={async () => { calls.push('sync'); }} onSessionReload={async () => { calls.push('reload'); }} />);
    expect(field('Price (currency/t), row 1')!.value).toBe('100');
    expect(field('Unit, row 1')!.value).toBe('kg/MWh_fuel');
    expect(button(mounted.container, 'Save')!.disabled).toBe(true);
    await setValue(field('Limit (t/year), row 1'), '50.5');
    await click(button(mounted.container, 'Save'));
    expect(calls).toEqual(['sync', 'save', 'reload']);
    expect(mockSave.mock.calls[0][0]).toEqual({
      pollutants: [{ name: 'SOx', price: 100, limit: 50.5 }],
      factors: [{ pollutant: 'SOx', carrier: 'coal', factor: 2, unit: 'kg/MWh_fuel' }], abatement: [],
    });
  });

  it('keeps the draft and shows the reason when the server refuses a row', async () => {
    mockSave.mockRejectedValue(new Error("price 'high' is not a number"));
    mounted = await mount(<PollutantsSection model={MODEL} />);
    await setValue(field('Price (currency/t), row 1'), 'high');
    await click(button(mounted.container, 'Save'));
    expect(mounted.container.querySelector('[role="alert"]')?.textContent).toContain('is not a number');
    expect(field('Price (currency/t), row 1')!.value).toBe('high');
    await click(button(mounted.container, 'Undo changes'));
    expect(field('Price (currency/t), row 1')!.value).toBe('100');
  });

  it('names the generators that are not counted', async () => {
    mockPreview.mockResolvedValue({ notes: [], pollutants: [{ name: 'SOx', prices: [], limits: [], notCounted: ['gas1'], horizonLimits: [], generators: [{ name: 'c1', carrier: 'coal', kgPerMwh: 5, removedKgPerMwh: 0 }] }] });
    mounted = await mount(<PollutantsSection model={MODEL} />);
    await click(button(mounted.container, 'Show what a run uses'));
    expect(mounted.container.querySelector('[data-preview]')?.textContent).toContain('Not counted, no factor given: gas1');
  });

  it('leaves blank cells out, so an unknown factor is never sent as 0', () => {
    expect(rulesOf({ pollutants: [{ name: 'SOx', price: ' ' }, {}], factors: [{ pollutant: 'SOx', carrier: 'coal', factor: '' }], abatement: [] }))
      .toEqual({ pollutants: [{ name: 'SOx' }], factors: [{ pollutant: 'SOx', carrier: 'coal' }], abatement: [] });
  });
});

describe('PollutantsCard', () => {
  it('prints tonnes, cost, shadow price, prices by window and what is not counted', async () => {
    const one = { removed: 1, cost: 700, byCarrier: [], byGenerator: [{ name: 'c1', carrier: 'coal', bus: 'b', tonnes: 7, removed: 1, cost: 700, energyMwh: 1000, kgPerMwh: 7 }] };
    const limit = { year: 2030, limit: 7, used: 7, binding: true };
    const data: PollutantResults = {
      definition: 'Units.', abatement: [{ equipment: 'scrubber', carrier: 'coal', generators: ['c1'], removal: { SOx: 0.9 }, variableCost: null, efficiencyLoss: 0.02, energyMwh: 1000, cost: 0 }],
      pollutants: [
        { ...one, name: 'CO2', tonnes: 900, notCounted: null, limits: [] },
        { ...one, name: 'SOx', tonnes: 7, notCounted: [{ name: 'gas1', carrier: 'gas' }], limits: [
          { ...limit, name: 'SOx limit 2030', shadowPrice: 7500, windows: [] },
          { ...limit, name: 'SOx limit 2031', shadowPrice: null, windows: [{ start: 'a', end: 'b', price: 1 }, { start: 'b', end: 'c', price: 3 }] },
        ] },
      ],
    };
    mounted = await mount(<PollutantsCard data={data} currencySymbol="$" />);
    const cells = (table: string) => Array.from(mounted!.container.querySelectorAll(`[data-table="${table}"] tbody tr`)).map((r) => Array.from(r.children).map((c) => c.textContent));
    expect(cells('pollutants')).toEqual([['CO2', '900', '1', '700', '—'], ['SOx', '7', '1', '700', '1']]);
    expect(cells('limits').map((r) => r[4])).toEqual(['7,500', '1 to 3 by window']);
    expect(cells('abatement')[0]).toEqual(['scrubber', 'coal', 'SOx 90%', '1,000', '2%', 'not stated']);
    expect(cells('generators')[0][3]).toBe('7');
    expect(mounted.container.querySelector('[role="note"]')?.textContent).toContain('SOx is not counted for gas1');
  });
});
