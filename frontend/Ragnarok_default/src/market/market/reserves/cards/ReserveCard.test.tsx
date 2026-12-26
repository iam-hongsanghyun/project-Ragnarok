import React from 'react';
import { describe, expect, it, jest } from '@jest/globals';
import { renderToStaticMarkup } from 'react-dom/server';
import { ReserveConfig, ReserveRegionResult, ReserveResult, StochasticConfig, WorkbookModel } from 'app/types';
import { ReserveSection } from '../sections/Reserve';
import { regionColumns, regionNames, setRegion } from '../sections/Regions';
import { defaultPathwayConfig } from 'market/structure/horizon/logic/pathway';
import { defaultRollingConfig } from 'market/structure/horizon/logic/rolling';
import { buildScenarioPreset } from 'run/scenarios/logic/scenarios';
import { ReserveCard } from './ReserveCard';

jest.mock('app/charts/echarts/useEChart', () => ({ useEChart: () => ({ current: null }) }));
jest.mock('results/results/analytics/cards/DonutChart', () => ({ DonutChart: () => null }));

const point = (value: number) => [{ label: '2030-01-01T00:00:00', value }];
const result = (patch: Partial<ReserveResult>): ReserveResult => ({
  enabled: true, requirementType: 'fixed', requirementMwSeries: point(130), providedMwSeries: point(110), priceSeries: point(500),
  byCarrier: [], byGenerator: [], summary: [], scarcityHours: 1, note: null, ...patch,
});
const card = (patch: Partial<ReserveResult>) => renderToStaticMarkup(<ReserveCard data={result(patch)} currencySymbol="EUR " />);

describe('flexible demand as a holder', () => {
  it('has a tick, and the names and the duration once it is on', () => {
    const section = (patch: Partial<ReserveConfig>) => renderToStaticMarkup(
      <ReserveSection stochasticConfig={{ enabled: false } as StochasticConfig} onReserveConfigChange={() => {}}
        reserveConfig={{ enabled: true, requirementType: 'fixed', fraction: 0.1, providers: 'all', reserveCost: 0, ...patch }} />);
    expect(section({})).toContain('Flexible demand holds it too');
    expect(section({})).not.toContain('Flexible demand resources');
    const on = section({ includeFlexDemand: true, flexDemandNames: 'job, move' });
    expect(on).toContain('value="job, move"');
    expect(on).toContain('Reserve duration (h)');
  });
});

describe('missing reserve', () => {
  it('is shown with its hours and cost', () => {
    const html = card({ shortfallPrice: 500, shortfallMwSeries: point(20), shortfallMwh: 20, shortfallHours: 1, shortfallCost: 10000 });
    expect(html).toContain('Reserve is missing: 20 MWh over 1 h');
    expect(html).toContain('EUR 10,000');
  });

  it('is not mentioned when nothing is missing, or in a run without a price', () => {
    expect(card({ shortfallPrice: 500, shortfallMwSeries: point(0), shortfallMwh: 0, shortfallHours: 0, shortfallCost: 0 })).not.toContain('missing');
    expect(card({})).not.toContain('missing');
  });
});

describe('the reserve settings', () => {
  const off = { enabled: false, scenarios: [] } as unknown as StochasticConfig;
  const config: ReserveConfig = { enabled: true, requirementType: 'fraction', fraction: 0.1, providers: 'all', reserveCost: 0 };
  const show = (patch: Partial<ReserveConfig>, stochastic = off) => renderToStaticMarkup(
    <ReserveSection reserveConfig={{ ...config, ...patch }} onReserveConfigChange={() => undefined} stochasticConfig={stochastic} />,
  );

  it('say what a blank shortfall price means, and show the one that is set', () => {
    expect(show({})).toContain('the reserve must be held in every snapshot');
    expect(show({ shortfallPrice: 700 })).toContain('value="700"');
    expect(show({ shortfallPrice: 700 })).toContain('Reserve may be missing at this price');
  });

  it('refuse only the stochastic mode', () => {
    expect(show({})).not.toContain('disabled');
    expect(show({}, { ...off, enabled: true })).toContain('Disable stochastic mode');
  });
});

describe('more products', () => {
  it('are shown one after the other, with their direction and response time', () => {
    const html = card({ name: 'Spinning', direction: 'up', responseMinutes: 10, series: 'r',
      products: [result({ name: 'Turn down', direction: 'down', responseMinutes: null, series: 'r2', requirementMwSeries: point(40) })] });
    expect(html).toContain('Spinning (up, within 10 min)');
    expect(html).toContain('Turn down (down)');
    expect(card({})).not.toContain('<h4>');
  });

  it('can be set, and a down product offers no largest unit', () => {
    const off = { enabled: false, scenarios: [] } as unknown as StochasticConfig;
    const config: ReserveConfig = { enabled: true, requirementType: 'fixed', requirementMw: 50, fraction: 0.1, providers: 'all', reserveCost: 0 };
    const show = (patch: Partial<ReserveConfig>) => renderToStaticMarkup(
      <ReserveSection reserveConfig={{ ...config, ...patch }} onReserveConfigChange={() => undefined} stochasticConfig={off} />,
    );
    expect(show({})).toContain('Add product');
    const down = show({ products: [{ name: 'Turn down', direction: 'down', requirementMw: 40, windError: 0.07 }] });
    expect(down).toContain('value="40"');
    expect(down).toContain('value="7"');
    expect(down).not.toContain('value="largestUnit"');
    expect(show({ products: [{ name: 'Fast', direction: 'up' }] })).toContain('value="largestUnit"');
    expect(show({ products: [{ name: 'Fast', direction: 'up', spinning: true }] })).toContain('Minimum stable load (%)');
  });
});

describe('by region', () => {
  const buses = [{ name: 'n', carrier: 'AC', region: 'north', zone: 1 }, { name: 's', carrier: 'AC', region: 'south', zone: 2 }, { name: 'h', carrier: 'H2', region: '', zone: null }];
  const off = { enabled: false, scenarios: [] } as unknown as StochasticConfig;
  const show = (patch: Partial<ReserveConfig>) => renderToStaticMarkup(
    <ReserveSection stochasticConfig={off} onReserveConfigChange={() => undefined} model={{ buses } as unknown as WorkbookModel}
      reserveConfig={{ enabled: true, requirementType: 'fixed', requirementMw: 50, fraction: 0.1, providers: 'all', reserveCost: 0, ...patch }} />);

  it('takes the columns and the regions from the buses', () => {
    expect(regionColumns(buses)).toEqual(['carrier', 'region', 'zone']);
    expect(regionNames(buses, 'region')).toEqual(['north', 'south']);
    expect(regionNames(buses, 'zone')).toEqual(['1', '2']);
  });

  it('keeps a row only while it states something', () => {
    const rows = setRegion([], 'north', { requirementMw: 60 });
    expect(rows).toEqual([{ region: 'north', requirementMw: 60 }]);
    expect(setRegion(rows, 'south', { requirementMw: null })).toBe(rows);
    expect(setRegion(rows, 'north', { requirementMw: null })).toEqual([]);
    expect(setRegion(rows, 'north', { requirementType: 'none' })).toEqual([{ region: 'north', requirementMw: 60, requirementType: 'none' }]);
  });

  it('shows regions and sharing once a column is chosen, for product 1 and for the others', () => {
    expect(show({})).toContain('the whole system');
    expect(show({})).not.toContain('Add sharing');
    const html = show({ regionColumn: 'region', regions: [{ region: 'south', requirementMw: 80 }, { region: 'west', fraction: 0.07 }],
      regionSharing: [{ to: 'south', from: 'north', mostMw: 20 }] });
    expect(html).toContain('aria-label="MW, south" min="0" step="any" placeholder="as product" value="80"');
    expect(html).toContain('west (no bus)');
    expect(html).toContain('value="7"');
    expect(html).toContain('aria-label="Sharing 1, most MW" min="0" step="any" placeholder="none" value="20"');
    expect(html).toContain('1 bus(es) have no value in region');
    const down = show({ products: [{ name: 'Down', direction: 'down', requirementMw: 5, regionColumn: 'region' }] });
    expect(down).toContain('aria-label="Requirement, north, product 2"');
    expect(down).not.toContain('value="largestUnit"');
  });

  it('is copied whole into a scenario', () => {
    const reserveConfig: ReserveConfig = { enabled: true, requirementType: 'fixed', fraction: 0.1, providers: 'all', reserveCost: 0, regionColumn: 'region',
      regions: [{ region: 'north', requirementMw: 60 }], products: [{ name: 'B', direction: 'up', regionColumn: 'region', regionSharing: [{ to: 'north', mostMw: 5 }] }] };
    const copy = buildScenarioPreset({ reserveConfig, constraints: [], pathwayConfig: defaultPathwayConfig(), rollingConfig: defaultRollingConfig() } as unknown as Parameters<typeof buildScenarioPreset>[0]).reserveConfig;
    expect(copy).toEqual(reserveConfig);
    expect(copy?.regions?.[0]).not.toBe(reserveConfig.regions?.[0]);
    expect(copy?.products?.[0].regionSharing?.[0]).not.toBe(reserveConfig.products?.[0].regionSharing?.[0]);
  });

  it('shows requirement, held, shared, missing, price and income of each region', () => {
    const region = (name: string, patch: Partial<ReserveRegionResult>): ReserveRegionResult => ({
      ...result({}), name, asks: true, receivedMwSeries: point(0), lentMwSeries: point(0), heldPriceSeries: point(0), ...patch });
    const html = card({ priceSeries: [], regionColumn: 'region', shortfallPrice: null, shortfallMwh: 12, shortfallHours: 1, shortfallCost: 360,
      sharing: [{ from: 'north', to: 'south', mostMw: 25, meanMw: 20, maxMw: 22 }],
      regions: [region('north', { asks: false, requirementMwSeries: point(0), lentMwSeries: point(21) }),
        region('south', { receivedMwSeries: point(19), priceSeries: point(71), byGenerator: [{ name: 'as', carrier: 'gas', meanReserveMw: 60, meanReservePriceRevenue: 4260 }] })] });
    for (const text of ['north (no requirement)', '>21<', '>19<', '>71<', '4,260', '>25<', 'all regions', 'At the shortfall prices of the regions that costs EUR 360']) expect(html).toContain(text);
    expect(html).not.toContain('No reserve price series');
  });
});
