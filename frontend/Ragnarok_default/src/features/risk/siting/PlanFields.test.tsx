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
  return <PlanFields potential={potential} plan={plan} onPlan={setPlan} model={{ buses: [{ name: 'A' }] } as never} carriers={['solar']} currency="$" busy="" onFiles={onFiles} onAvailability={none} onForget={none} onWeather={none} />;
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

it('the tables show a problem that has no row', async () => {
  const preview = { totals: { cells: 40 }, groups: [], leftOutByReason: [], leftOut: [], plants: [], limits: [], notes: [], problems: [{ row: null, name: '', reason: '3 cells are below 0' }] } as unknown as Preview;
  mounted = await mount(<PreviewTables preview={preview} currency="$" />);
  expect(mounted.container.textContent).toContain('Cells that cannot be used');
  expect(mounted.container.textContent).toContain('3 cells are below 0');
});
