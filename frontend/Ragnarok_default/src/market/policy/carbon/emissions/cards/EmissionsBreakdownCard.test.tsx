/** The emissions breakdown prints the server's total and the share of each carrier. */
import React from 'react';
import { renderToStaticMarkup as toMarkup } from 'react-dom/server';
import { describe, expect, jest, test } from '@jest/globals';
import { EmissionsBreakdownCard } from './EmissionsBreakdownCard';

jest.mock('app/charts/echarts/useEChart', () => ({ useEChart: () => ({ current: null }) }));

describe('emissions breakdown', () => {
  test('emissions breakdown: totals and carrier share come from the server', () => {
    const data = {
      byCarrier: [{ carrier: 'gas', emissions_tco2: 300, energy_mwh: 600, intensity_kg_mwh: 500 }],
      byGenerator: [],
    };
    const totals = { totalTco2: 300, totalEnergyMwh: 600, averageIntensityKgPerMwh: 500, byCarrier: [{ carrier: 'gas', sharePct: 42.5 }] };
    const html = toMarkup(<EmissionsBreakdownCard data={data as never} totals={totals} />);
    expect(html).toContain('42.5%');
    expect(html).toContain('500 kg CO₂e/MWh');
    expect(toMarkup(<EmissionsBreakdownCard data={data as never} />)).not.toContain('42.5%');
  });
});
