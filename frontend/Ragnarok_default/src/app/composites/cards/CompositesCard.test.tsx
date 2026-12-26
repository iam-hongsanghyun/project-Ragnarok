/**
 * CompositesCard: one row per composite from the plant results payload; starts by tier with their cost, BESS cycles, H2 share and
 * avoided CO2, LCOH; a run without composites says so.
 */
import React from 'react';
import { afterEach, describe, expect, it, jest } from '@jest/globals';
import { fetchPlantResults, type PlantResults } from 'app/composites/api';
import { CompositesCard } from './CompositesCard';
import { mount, settle, type Mounted } from 'app/testing/dom';

jest.mock('app/composites/api');
const mockResults = jest.mocked(fetchPlantResults);

const base = { operatingCost: 0, fixedCost: 0, fuelCost: 0, warnings: [] as string[] };
const payload: PlantResults = {
  currency: 'EUR', windowYears: 0.0192, totals: {},
  plants: [
    { ...base, plantId: 'cofire', type: 'cofiring_network', label: 'cofire', capacityMwEl: 200, generationMwh: 9000, capacityFactor: 0.62, totalCost: 1234,
      starts: 4, startCosts: { starts: { hot: 2, warm: 1, cold: 1 }, startCost: 12000, nativeStartUpCost: 8000, tierIncrement: 4000, basis: '' },
      cofiring: { hoursOn: 10, maxHourlyEnergyShare: 0.2, minHourlyEnergyShare: 0.1 },
      fuel: { gasMwhTh: 1, h2MwhTh: 1, totalMwhTh: 2, h2EnergyShare: 0.114, h2VolShare: 0.3 }, emissions: { actualT: 1, gasOnlyBaselineT: 2, avoidedT: 1234, avoidedShare: 0.11 } },
    { ...base, plantId: 'ccgt', type: 'ccgt', label: 'ccgt', capacityMwEl: 200, generationMwh: 5000, capacityFactor: 0.5, totalCost: 7,
      fuel: { gasMwhTh: 9, h2MwhTh: 0, totalMwhTh: 9, h2EnergyShare: 0, h2VolShare: 0 }, emissions: { actualT: 1, gasOnlyBaselineT: 1, avoidedT: 0, avoidedShare: 0 } },
    { ...base, plantId: 'bess', type: 'bess', label: 'bess', capacityMwEl: 50, generationMwh: 100, capacityFactor: 0.1, totalCost: 10, storage: { chargeMwh: 1, dischargeMwh: 1, energyCapacityMwh: 200, equivalentCycles: 1.5 } },
    { ...base, plantId: 'p2x', type: 'p2x', label: 'p2x', totalCost: 5, p2x: { lcohPerKg: 4.34, h2Tonnes: 151, electrolyserCapacityFactor: 0.94, products: { NH3: { costPerTonne: 990, producedTonnes: 10 } } } },
  ],
};

let mounted: Mounted | null = null;
afterEach(async () => { await mounted?.unmount(); mounted = null; jest.resetAllMocks(); });

describe('CompositesCard', () => {
  it('summarises each composite', async () => {
    mockResults.mockResolvedValue(payload);
    mounted = await mount(<CompositesCard currencySymbol="€" runName="r" />);
    await settle();
    const rows = Array.from(mounted.container.querySelectorAll('tbody tr')).map((r) => Array.from(r.children).map((c) => c.textContent));
    expect(rows[0].slice(0, 6)).toEqual(['cofire', 'cofiring_network', '200', '9,000', '62 %', 'hot 2, warm 1, cold 1; cost 12,000']);
    expect(rows[0][7]).toContain('H2 11.4 % of fuel; avoided 1,234 tCO2');
    expect(rows[1][7]).toBe('—');                                  // plain CCGT: no blend, no avoided CO2
    expect(rows[2][6]).toBe('1.5');
    expect(rows[3][8]).toBe('LCOH 4.34 per kg H2; NH3 990 per t');
    expect(mockResults).toHaveBeenCalledWith('r', undefined, null);
  });

  it('shows what a plant did in each configuration and transition, and when', async () => {
    const use = { variableOmCost: 10, fuelMwhTh: 100, meanEfficiency: 0.4 };
    const found = {
      used: true, single: false, capacityMw: 200, start: 'gt', offHours: 1, transitionCount: 1, transitionCost: 150, generationMwh: 400, fuelMwhTh: 800, meanEfficiency: 0.5,
      byConfiguration: [{ ...use, name: 'gt', minMw: 20, maxMw: 60, hours: 2, generationMwh: 40, entries: 0 }, { ...use, name: 'cc', minMw: 80, maxMw: 200, hours: 1, generationMwh: 180, entries: 1 }],
      transitions: [{ ...use, from: 'gt', to: 'cc', hours: 1, generationMwh: 60, count: 1, cost: 150 }],
      series: { snapshots: ['t0', 't1', 't2', 't3', 't4'], configuration: ['gt', 'gt', 'gt -> cc', 'cc', 'off'], generationMw: [], fuelMw: [] },
    };
    mockResults.mockResolvedValue({ ...payload, plants: [{ ...base, plantId: 'multi', type: 'ccgt', label: 'multi', totalCost: 0, configurations: found }] });
    mounted = await mount(<CompositesCard currencySymbol="€" runName="r" />);
    await settle();
    const table = mounted.container.querySelector('table[aria-label="Configurations of multi"]') as HTMLElement;
    const rows = Array.from(table.querySelectorAll('tbody tr')).map((r) => Array.from(r.children).map((c) => c.textContent));
    expect(rows.map((r) => r[0])).toEqual(['gt', 'cc', 'gt → cc', 'off', 'Plant']);
    expect(rows[2]).toEqual(['gt → cc', '1', '1', '60', '100', '40 %', '10', '150']);
    const bars = Array.from(mounted.container.querySelectorAll('.cmp-strip rect title')).map((t) => t.textContent);
    expect(bars).toEqual(['gt: t0 to t1 (2 snapshots)', 'gt -> cc: t2 to t2 (1 snapshots)', 'cc: t3 to t3 (1 snapshots)', 'off: t4 to t4 (1 snapshots)']);
  });

  it('shows the water balance of every dam of a hydro cascade', async () => {
    const dam = { bus: 'grid', capacityMw: 50, capacityFactor: 0.5, revenueAtBusPrice: 1, balanceErrorM3: 0, underWayAtEndM3: 0, storageChangeM3: -100 };
    mockResults.mockResolvedValue({ ...payload, plants: [{ ...base, plantId: 'river', type: 'hydro_cascade', label: 'river', totalCost: 0, dams: [
      { ...dam, name: 'up', downstream: 'low', generationMwh: 288, inflowM3: 288000, arrivalsM3: 0, turbinedM3: 280000, spilledM3: 8100, startVolumeM3: 100, endVolumeM3: 0, minReleaseM3s: 5, maxReleaseM3s: 20, waterValuePerM3: 0.05 },
      { ...dam, name: 'low', downstream: null, generationMwh: 1, inflowM3: 0, arrivalsM3: 288100, turbinedM3: 1, spilledM3: 1, startVolumeM3: 0, endVolumeM3: 0, minReleaseM3s: 0, maxReleaseM3s: 1, waterValuePerM3: 0 }] }] });
    mounted = await mount(<CompositesCard currencySymbol="€" runName="r" />);
    await settle();
    const rows = Array.from(mounted.container.querySelectorAll('table[aria-label="Dams of river"] tbody tr')).map((r) => Array.from(r.children).map((c) => c.textContent));
    expect(rows[0]).toEqual(['up', 'low', '288', '288,000', '0', '280,000', '8,100', '100', '0', '5 to 20', '0.05']);
    expect(rows[1][1]).toBe('outlet');
  });

  it('says so with no run and with no composites', async () => {
    mounted = await mount(<CompositesCard currencySymbol="€" />);
    expect(mounted.container.textContent).toContain('read from a stored run');
    await mounted.unmount();
    mockResults.mockRejectedValue(new Error("This run's model has no plants (no `plant` column)."));
    mounted = await mount(<CompositesCard currencySymbol="€" runName="r" />);
    await settle();
    expect(mounted.container.textContent).toContain('no composite assets');
  });
});
