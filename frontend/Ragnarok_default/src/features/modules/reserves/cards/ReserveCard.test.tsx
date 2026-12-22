import React from 'react';
import { describe, expect, it, jest } from '@jest/globals';
import { renderToStaticMarkup } from 'react-dom/server';
import { ReserveConfig, ReserveResult, StochasticConfig } from 'lib/types';
import { ReserveSection } from '../sections/Reserve';
import { ReserveCard } from './ReserveCard';

jest.mock('shared/echarts/useEChart', () => ({ useEChart: () => ({ current: null }) }));
jest.mock('features/results/cards/DonutChart', () => ({ DonutChart: () => null }));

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
