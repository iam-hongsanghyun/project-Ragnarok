/** The questions of the plan: what each kind of file is asked, and what the answers put in the plan. */
import React, { act, useState } from 'react';
import { afterEach, beforeEach, describe, expect, it, jest } from '@jest/globals';
import { mount, type Mounted } from 'shared/testing/dom';
import type { Potential, Preview } from './api';
import type { Plan } from './logic/plan';
import { PlanFields } from './PlanFields';
import { PreviewTables } from './PreviewTables';

const PLAN = {
  mapping: { layer: 'mw', crs: '', name: '', lat: '', lon: '', carrier: '', carrierValue: 'solar', mw: '', availability: '', class: '', cost: '', built: '', region: '' },
  raster: { band: null, holds: '', mwPerKm2: null, nodata: null, second: '', secondLayer: '', secondBand: null },
  sharing: { method: 'nearest', within: '', regionColumn: '', maxDistanceKm: null }, buses: { names: [], carriers: [], minKv: null, maxKv: null },
  cut: { sizeMw: {}, byClass: false, bestClass: '', wholeUnits: false }, availability: { utcOffset: null, missing: '', flat: {} },
  weather: { source: '', dateFrom: '', dateTo: '', kinds: {}, performanceRatio: null, gridPoints: null }, standing: { mode: '', take: '' },
  mix: { on: false, by: '', regionColumn: '', totalMw: {}, regionMw: {}, generationWeight: null, residualWeight: null, shape: '', scope: '', standingCarriers: null, generationHours: null, residualHours: null },
  entry: { way: '', years: [], terms: {}, connectionCostPerMwKm: null, discountRate: null },
} as unknown as Plan;
const RASTER = {
  id: 'p', name: 'mw', filename: 'mw.tif', createdAt: '', kind: 'raster', layers: ['mw', 'grade'], columns: [], rows: 0, sample: [], crs: 'EPSG:4326', error: '', plan: PLAN, availability: null, weather: null,
  raster: { width: 10, height: 4, bands: ['Band 1', 'Band 2'], others: [{ name: 'mw', bands: ['Band 1', 'Band 2'] }, { name: 'grade', bands: ['Band 1'] }] },
} as unknown as Potential;
const TABLE = { ...RASTER, kind: 'points', raster: null, layers: [], columns: ['lat', 'lon', 'mw'] } as Potential;

let mounted: Mounted | null = null;
let now: Plan;
beforeEach(() => localStorage.clear());
afterEach(async () => { await mounted?.unmount(); mounted = null; });

function Host({ potential, onFiles }: { potential: Potential; onFiles: (files: File[]) => void }) {
  const [plan, setPlan] = useState(PLAN);
  now = plan;
  const none = () => undefined;
  return <PlanFields potential={potential} plan={plan} onPlan={setPlan} model={{ buses: [{ name: 'A', zone: 'n' }, { name: 'B', zone: '' }], generators: [{ name: 'g', carrier: 'solar' }, { name: 'h', carrier: 'gas' }] } as never} carriers={['solar']} currency="$" busy="" onFiles={onFiles} onAvailability={none} onForget={none} onWeather={none} />;
}
const shown = (label: string) => mounted!.container.querySelector<HTMLSelectElement>(`select[aria-label="${label}"]`);
const choose = (label: string, value: string) => act(async () => { const s = shown(label)!; s.value = value; s.dispatchEvent(new Event('change', { bubbles: true })); });

describe('questions of the plan', () => {
  it('asks a raster for its band and what a cell holds, and not for columns', async () => {
    mounted = await mount(<Host potential={RASTER} onFiles={() => undefined} />);
    expect(shown('Band with the potential')!.options).toHaveLength(3);
    expect(shown('Greatest MW')).toBeNull();
    expect(mounted.container.querySelector('[aria-label="MW per km2"]')).toBeNull();
    await choose('Band with the potential', '2');
    await choose('A cell holds', 'share');
    expect(mounted.container.querySelector('[aria-label="MW per km2"]')).not.toBeNull();
    expect(now.raster).toMatchObject({ band: 2, holds: 'share' });
  });

  it('takes a second raster for the class, asks which class is the best, and hands over more files', async () => {
    const onFiles = jest.fn();
    mounted = await mount(<Host potential={RASTER} onFiles={onFiles} />);
    expect(shown('Best class')).toBeNull();
    await choose('A second raster holds', 'class');
    await choose('Second raster', 'grade');
    await choose('Best class', 'highest');
    expect([now.raster.second, now.raster.secondLayer, now.cut.bestClass]).toEqual(['class', 'grade', 'highest']);
    const input = mounted.container.querySelector<HTMLInputElement>('input[type="file"][multiple]')!;
    Object.defineProperty(input, 'files', { value: [new File(['x'], 'more.tif')] });
    await act(async () => { input.dispatchEvent(new Event('change', { bubbles: true })); });
    expect((onFiles.mock.calls[0][0] as File[]).map((f) => f.name)).toEqual(['more.tif']);
  });

  it('asks a table for its columns and not for a raster', async () => {
    mounted = await mount(<Host potential={TABLE} onFiles={() => undefined} />);
    expect(shown('A cell holds')).toBeNull();
    expect(mounted.container.textContent).toContain('1. Columns of the file');
  });
});

describe('the best mix', () => {
  const at = <T extends HTMLElement = HTMLInputElement>(label: string) => mounted!.container.querySelector<T>(`[aria-label="${label}"]`)!;
  const click = (el: HTMLElement) => act(async () => { el.click(); });
  const type = (label: string, value: string) => act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(at(label), value);
    at(label).dispatchEvent(new Event('input', { bubbles: true }));
  });
  const boxOf = (text: string) => Array.from(mounted!.container.querySelectorAll('label')).find((l) => l.textContent!.includes(text))!.querySelector('input')!;

  it('is off, states nothing by itself, and takes totals by region', async () => {
    mounted = await mount(<Host potential={TABLE} onFiles={() => undefined} />);
    expect(shown('The totals hold')).toBeNull();
    await click(boxOf('Enter only a stated total'));
    expect(now.mix).toEqual({ ...PLAN.mix, on: true });
    await choose('The totals hold', 'all');
    await type('Total solar (MW)', '80');
    expect(now.mix.totalMw).toEqual({ solar: 80 });
    await choose('The totals hold', 'region');
    await choose('Region column of the mix', 'zone');
    await type('Total solar in n (MW)', '50');
    await type('Total solar in (no region) (MW)', '0');
    expect(now.mix.regionMw).toEqual({ n: { solar: 50 }, '(no region)': { solar: 0 } });
    await type('Weight of generation', '1');
    await choose('What counts of the residual load', 'peak');
    expect(Array.from(shown('What counts of the residual load')!.options).map((o) => o.value)).toEqual(['', 'squares', 'peak', 'above_zero']);
    expect([now.mix.generationWeight, now.mix.residualWeight, now.mix.shape]).toEqual([1, null, 'peak']);
  });

  it('tells "none" from "not stated" for the plants that stand', async () => {
    mounted = await mount(<Host potential={TABLE} onFiles={() => undefined} />);
    await click(boxOf('Enter only a stated total'));
    await click(boxOf('None'));
    expect(now.mix.standingCarriers).toEqual([]);
    await click(at('Take off solar'));
    expect(now.mix.standingCarriers).toEqual(['solar']);
    await click(at('Take off solar'));
    expect(now.mix.standingCarriers).toBeNull();
  });

  it('gives a weight to a cell, a month, an hour or all, and goes back to none', async () => {
    mounted = await mount(<Host potential={TABLE} onFiles={() => undefined} />);
    await click(boxOf('Enter only a stated total'));
    await click(boxOf('Generation counts differently'));
    expect(now.mix.generationHours!.flat()).toEqual(Array(288).fill(null));
    await type('Weight to give: Generation', '2');
    await click(at('July 19:00'));
    await click(at('Hour 12'));
    const table = now.mix.generationHours!;
    expect([table.length, table[0].length, table[6][19], table[3][12], table[3][11]]).toEqual([12, 24, 2, 2, null]);
    await type('Weight to give: Generation', '0');
    await click(at('January'));
    expect(now.mix.generationHours![0]).toEqual(Array(24).fill(0));
    await type('Weight to give: Generation', '-1');
    await click(at('January'));
    expect(now.mix.generationHours![0]).toEqual(Array(24).fill(0));
    await type('Weight to give: Generation', '');
    await click(mounted.container.querySelector<HTMLElement>('[title="Give it to every month and hour"]')!);
    expect(now.mix.generationHours!.flat()).toEqual(Array(288).fill(null));
    await click(boxOf('Generation counts differently'));
    expect(now.mix.generationHours).toBeNull();
  });

  it('is not asked for an expansion', async () => {
    mounted = await mount(<Host potential={TABLE} onFiles={() => undefined} />);
    await choose('Way into the model', 'expansion');
    expect(mounted.container.textContent).toContain('Not for expansion');
  });

  it('is shown beside the best for each term, with the residual load before and after', async () => {
    const before = { peakMw: 100, aboveZeroMwh: 160, surplusMwh: 0 };
    const preview = { totals: { cells: 0 }, groups: [], leftOutByReason: [], leftOut: [], plants: [], limits: [], notes: [], problems: [], mix: {
      values: { mix: { generation: 50, residual: 81 }, generation: { generation: 60, residual: 99 }, residual: { generation: 40, residual: 77 } }, shape: 'peak', generationMwh: 55,
      totals: [{ region: 'n', carrier: 'solar', totalMw: 60, potentialMw: 120 }], buses: [{ bus: 'A', carrier: 'solar', potentialMw: 60, chosenMw: 12 }], residual: [{ region: '', before, after: { peakMw: 81, aboveZeroMwh: 90, surplusMwh: 3 } }],
    } } as unknown as Preview;
    mounted = await mount(<PreviewTables preview={preview} currency="$" />);
    const rows = Array.from(mounted.container.querySelectorAll('tr')).map((r) => Array.from(r.children).map((c) => c.textContent));
    expect(rows).toEqual(expect.arrayContaining([['This mix', '50', '81'], ['Best for the residual load alone', '40', '77'], ['Whole system', '100', '81', '160', '90', '0', '3'], ['A', 'solar', '12', '60']]));
    expect(mounted.container.textContent).toContain('peak (weighted MW)');
  });
});

it('the tables show a problem that has no row', async () => {
  const preview = { totals: { cells: 40 }, groups: [], leftOutByReason: [], leftOut: [], plants: [], limits: [], notes: [], problems: [{ row: null, name: '', reason: '3 cells are below 0' }] } as unknown as Preview;
  mounted = await mount(<PreviewTables preview={preview} currency="$" />);
  expect(mounted.container.textContent).toContain('Cells that cannot be used');
  expect(mounted.container.textContent).toContain('3 cells are below 0');
});
