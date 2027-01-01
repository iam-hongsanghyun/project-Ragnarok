import React from 'react';
import { describe, expect, it, jest } from '@jest/globals';
import { renderToStaticMarkup } from 'react-dom/server';
import { DayAheadConfig, DayAheadResult } from 'app/types';
import { defaultPathwayConfig } from 'app/run_settings/logic/pathway';
import { defaultRollingConfig } from 'app/run_settings/logic/rolling';
import { DayAheadSection } from 'market/market/day_ahead/sections/DayAhead';
import { buildScenarioPreset } from 'app/run_settings/logic/scenarios';
import { defaultDayAheadConfig } from 'market/market/day_ahead/logic/settings';
import { DayAheadCard } from './DayAheadCard';

jest.mock('app/charts/echarts/useEChart', () => ({ useEChart: () => ({ current: null }) }));

const error = { forecastMwh: 160, actualMwh: 180, biasMw: -10, meanAbsoluteErrorMw: 10, largestErrorMw: 10 };
const RESULT: DayAheadResult = {
  rows: 2, realTimeSolves: 2, priced: true, stopped: null, slowUnits: [], fastUnits: [],
  missedLimits: [{ time: '2030-01-01 02:00', limit: 'coal share', amount: 17 }],
  released: [{ time: '2030-01-01 01:00', component: 'generators', name: 'coal' }],
  cost: {
    dayAhead: 2000, realTime: 3000, difference: 1000, operatingDayAhead: 2000, operatingRealTime: 3000,
    sheddingDayAhead: 0, sheddingRealTime: 0, reserveDayAhead: 0, reserveRealTime: 0,
  },
  shedMwh: { dayAhead: 0, realTime: 0 }, forecast: { load: error, renewable: error }, reserve: [], reserveHeldPct: 0,
  assets: [{
    component: 'Generator', name: 'gas', carrier: 'gas', shedding: false, dayAheadMwh: 40, realTimeMwh: 60, upMwh: 20, downMwh: 0,
    dayAheadRevenue: 2000, realTimeRevenue: 1000, reserveRevenue: 0, revenue: 3000,
  }],
  series: [{ snapshot: 't0', loadForecast: 80, load: 90, renewableForecast: 0, renewable: 0, priceDayAhead: 50, priceRealTime: 50 }],
};

const card = (patch: Partial<DayAheadResult>) => renderToStaticMarkup(<DayAheadCard currencySymbol="$" data={{ ...RESULT, ...patch }} />);

describe('the day-ahead card', () => {
  it('shows both costs, the settlement and a state that was given up', () => {
    const html = card({});
    expect(html).toContain('$3,000');
    expect(html).toContain('+1,000 against the plan');
    expect(html).toContain('coal at 2030-01-01 01:00');
    expect(html).toContain('<td class="num">20</td><td class="num">0</td><td class="num">2,000</td><td class="num">1,000</td><td class="num">0</td><td class="num">3,000</td>');
  });

  it('names a limit that real time could not keep', () => {
    expect(card({})).toContain('coal share missed by 17 at 2030-01-01 02:00');
    expect(card({ missedLimits: undefined })).not.toContain('could not be kept');
  });

  it('says when there are no prices and leaves the revenue open', () => {
    const html = card({ priced: false, assets: [{ ...RESULT.assets[0], dayAheadRevenue: null, realTimeRevenue: null, revenue: null }] });
    expect(html).toContain('No settlement');
    expect(html).toContain('<td class="num">-</td>');
  });
});

describe('the day-ahead settings', () => {
  const show = (patch: Partial<DayAheadConfig>, rolling = true) => renderToStaticMarkup(
    <DayAheadSection dayAheadConfig={{ ...defaultDayAheadConfig(), ...patch }} onDayAheadConfigChange={() => undefined}
      rollingConfig={{ ...defaultRollingConfig(), enabled: rolling }} />,
  );

  it('are hidden while off, and say when rolling horizon is missing', () => {
    expect(show({})).not.toContain('Forecast error');
    expect(show({}, false)).toContain('Needs Rolling horizon');
  });

  it('show the storage band only with a look-ahead', () => {
    expect(show({ enabled: true, loadErrorPct: 7 })).toContain('value="7"');
    expect(show({ enabled: true })).not.toContain('Storage price band');
    expect(show({ enabled: true, lookaheadHours: 0 })).toContain('Storage price band');
  });

  it('are kept in a scenario; one saved before them has them switched off', () => {
    const base = {
      snapshotStart: 0, snapshotEnd: 24, snapshotWeight: 1, carbonPrice: 0, discountRate: 0, forceLp: false, enableLoadShedding: true, loadSheddingCost: 1,
      pathwayConfig: defaultPathwayConfig(), rollingConfig: defaultRollingConfig(), constraints: [],
    } as unknown as Parameters<typeof buildScenarioPreset>[0];
    expect(buildScenarioPreset(base).dayAheadConfig).toEqual(defaultDayAheadConfig());
    const on = { ...defaultDayAheadConfig(), enabled: true, windErrorPct: 12 };
    expect(buildScenarioPreset({ ...base, dayAheadConfig: on }).dayAheadConfig).toEqual(on);
  });
});
