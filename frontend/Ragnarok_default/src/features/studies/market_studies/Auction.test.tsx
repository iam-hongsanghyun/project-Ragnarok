/** The auction part of the Market simulation section (settings, rows, refusal) and the results card. */
import React from 'react';
import { afterEach, describe, expect, it, jest } from '@jest/globals';
import { defaultAuctionConfig, defaultMarketSimConfig, defaultReserveConfig } from 'features/run/scenarios/logic/scenarios';
import { saveAuctionInputs } from 'features/studies/market_studies/api';
import { AuctionCard } from 'features/studies/market_studies/cards/AuctionCard';
import { AuctionSettings, auctionRowsOf } from 'features/studies/market_studies/sections/Auction';
import { MarketSimulationSection, type MarketSimulationSectionProps } from 'features/studies/market_studies/sections/MarketSimulation';
import type { AuctionConfig, MarketSimulationResult, ReserveConfig, WorkbookModel } from 'lib/types';
import { button, click, mount, setValue, type Mounted } from 'shared/testing/dom';

jest.mock('features/studies/market_studies/api');
jest.mock('shared/echarts/useEChart', () => ({ useEChart: () => ({ current: null }) }));
const mockSave = jest.mocked(saveAuctionInputs);

const MODEL = {
  generators: [{ name: 'coal' }], buses: [{ name: 'n', zone: 'North' }, { name: 's', zone: 'South' }],
  RAGNAROK_AuctionBlocks: [{ name: 'k', generator: 'coal', price: 30, quantity: 20, from: '2030-01-01 00:00', to: '2030-01-01 05:00', repeat: 'daily' }],
} as unknown as WorkbookModel;

let mounted: Mounted | null = null;
afterEach(async () => { await mounted?.unmount(); mounted = null; jest.resetAllMocks(); });
const field = (label: string) => mounted!.container.querySelector<HTMLInputElement>(`[aria-label="${label}"]`);
const settings = (value: Partial<AuctionConfig>, onChange: (p: Partial<AuctionConfig>) => void = () => undefined, extra = {}) =>
  <AuctionSettings value={{ ...defaultAuctionConfig(), ...value }} onChange={onChange} model={MODEL} {...extra} />;

describe('AuctionSettings', () => {
  it('passes a choice on, and shows the zone settings and limits only with zones', async () => {
    const onChange = jest.fn();
    mounted = await mount(settings({}, onChange));
    expect(mounted.container.textContent).not.toContain('Limits between zones');
    await click(button(mounted.container, 'Zones'));
    expect(onChange).toHaveBeenCalledWith({ network: 'zones' });
    await mounted.unmount();
    mounted = await mount(settings({ network: 'zones' }, onChange));
    expect(mounted.container.textContent).toContain('Limits between zones');
    await click(button(mounted.container, 'Best without loss'));
    expect(onChange).toHaveBeenLastCalledWith({ blockLoss: 'exact' });
  });

  it('saves the changed sheets between a push and a reload of the model', async () => {
    const calls: string[] = [];
    mockSave.mockImplementation(async (rows) => { calls.push('save'); return rows; });
    mounted = await mount(settings({}, undefined, { onSessionSync: async () => { calls.push('sync'); }, onSessionReload: async () => { calls.push('reload'); } }));
    expect(button(mounted.container, 'Save rows')!.disabled).toBe(true);
    await setValue(field('Blocks: Price (currency/MWh), row 1'), '35.5');
    await click(button(mounted.container, 'Save rows'));
    expect(calls).toEqual(['sync', 'save', 'reload']);
    expect(mockSave.mock.calls[0][0]).toEqual({ offers: [], limits: [], reserves: [], blocks: [{ ...(MODEL.RAGNAROK_AuctionBlocks as object[])[0], price: 35.5 }] });
  });

  it('keeps the draft and shows the reason when the server refuses a row', async () => {
    mockSave.mockRejectedValue(new Error("the model has no generator 'peat'"));
    mounted = await mount(settings({}));
    await setValue(field('Blocks: Generator, row 1'), 'peat');
    await click(button(mounted.container, 'Save rows'));
    expect(mounted.container.querySelector('[role="alert"]')?.textContent).toContain("no generator 'peat'");
    expect(field('Blocks: Generator, row 1')!.value).toBe('peat');
  });

  it('names the reserve products that are cleared, offers their rows, and warns about storage on the price rule', async () => {
    const reserve = { ...defaultReserveConfig(), enabled: true, products: [{ name: 'down', direction: 'down', includeStorageUnits: true }] } as ReserveConfig;
    mounted = await mount(settings({}));
    expect(mounted.container.textContent).toContain('No reserve is cleared');
    expect(button(mounted.container, 'Add reserve offer')).toBeFalsy();
    await mounted.unmount();
    mounted = await mount(settings({}, undefined, { reserve }));
    expect(mounted.container.textContent).toContain('Cleared together with energy: Reserve, down.');
    expect(mounted.container.textContent).toContain('or the run stops');
    await click(button(mounted.container, 'Add reserve offer'));
    await setValue(field('Reserve offers: Product, row 1'), 'down');
    await setValue(field('Reserve offers: Unit, row 1'), 'coal');
    await setValue(field('Reserve offers: Price (currency/MW and hour), row 1'), '4');
    await click(button(mounted.container, 'Save rows'));
    expect(mockSave.mock.calls[0][0].reserves).toEqual([{ product: 'down', unit: 'coal', price: 4 }]);
    await mounted.unmount();
    mounted = await mount(settings({ storage: 'cleared' }, undefined, { reserve }));
    expect(mounted.container.textContent).not.toContain('or the run stops');
  });

  it('leaves blank cells and rows out and keeps a text in a number cell for the server', () => {
    expect(auctionRowsOf({ offers: [{ generator: 'coal', price: ' 5 ', quantity: 'many', from: '' }, {}], blocks: [], limits: [], reserves: [] }).offers)
      .toEqual([{ generator: 'coal', price: 5, quantity: 'many' }]);
  });
});

it('switches the market simulation to the auction and warns about strategic bidding', async () => {
  const onMarketSimConfigChange = jest.fn();
  const off = { enabled: false };
  const show = (patch: object) => (
    <MarketSimulationSection {...({
      powerFlowConfig: off, rollingConfig: off, stochasticConfig: off, pathwayConfig: off, samplingConfig: off, sclopfConfig: off, onMarketSimConfigChange,
      marketSimConfig: { ...defaultMarketSimConfig(), enabled: true, ...patch },
    } as unknown as MarketSimulationSectionProps)} />
  );
  mounted = await mount(show({}));
  await click(button(mounted.container, 'Auction'));
  expect(onMarketSimConfigChange).toHaveBeenCalledWith(expect.objectContaining({ engine: 'auction' }));
  await mounted.unmount();
  mounted = await mount(show({ engine: 'auction', auction: { ...defaultAuctionConfig(), storage: 'cleared' }, strategic: { enabled: true, owner: '', strategy: 'markup' } }));
  expect(mounted.container.textContent).toContain('merit-order stack only');
  expect(mounted.container.textContent).not.toContain('Storage rule');
});

describe('AuctionCard', () => {
  const zone = { minPrice: 20, maxPrice: 50, loadMWh: 100, generationMWh: 250, unservedMWh: 0, loadPayment: 1 };
  const data = {
    currency: '$', units: [{ name: 'gas', starts: 2, startCost: 600, makeWhole: 150 }],
    auction: {
      settings: { network: 'zones', hours: 24 }, auctions: 2, gap: 0, solves: 2, welfare: 0,
      zones: [{ zone: 'North', avgPrice: 20, ...zone }, { zone: 'South', avgPrice: 50, ...zone }],
      zonePrices: [{ label: '', timestamp: '2030-01-01T00:00:00', period: null, values: { North: 20, South: 50 } }],
      connections: [{ name: 'North - South', from: 'North', to: 'South', forwardMWh: 100, backMWh: 0, fullHours: 1, rent: 3000 }],
      blocks: [{ name: 'k', generator: 'coal', zone: 'North', from: '2030-01-01T00:00:00', to: '2030-01-01T05:00:00', offerPrice: 40, quantityMW: 50, accepted: 1, energyMWh: 50, averagePrice: 20, surplus: -1000, status: 'loss', parent: null, group: null }],
      settlement: { loadPayment: 11000, unitRevenue: 8000, storageRevenue: 0, congestionRent: 3000, makeWhole: 150, makeWholePerMWh: 1.5 },
    },
  } as unknown as MarketSimulationResult;
  const cells = (table: string) => Array.from(mounted!.container.querySelectorAll(`[data-table="${table}"] tbody td`)).map((c) => c.textContent);

  it('shows who pays, the zones, the connections, the blocks and the units that were paid extra', async () => {
    mounted = await mount(<AuctionCard data={data} />);
    expect(cells('settlement')).toEqual(['11,000', '8,000', '0', '3,000', '150', '1.5']);
    expect(cells('zones').slice(0, 2)).toEqual(['North', '20']);
    expect(cells('connections').slice(-2)).toEqual(['1', '3,000']);
    expect(cells('blocks').slice(-2)).toEqual(['-1,000', 'Accepted, below its offer']);
    expect(cells('units')).toEqual(['gas', '2', '600', '150']);
  });

  it('shows price, amounts, payment and holders of each reserve product', async () => {
    const reserves = [{ name: 'spin', direction: 'up', avgPrice: 40, maxPrice: 45, requiredMWh: 90, heldMWh: 80, missingMWh: 10, payment: 3200, units: [{ name: 'gas', heldMWh: 80, revenue: 3200 }] }];
    const auction = { ...data.auction!, reserves, settlement: { ...data.auction!.settlement, reservePayment: 3200 } } as MarketSimulationResult['auction'];
    mounted = await mount(<AuctionCard data={{ ...data, auction }} />);
    expect(cells('reserves')).toEqual(['spin', 'Up', '40', '45', '90', '80', '10', '3,200', 'gas (80, 3,200)']);
    expect(cells('settlement').slice(-1)).toEqual(['3,200']);
  });

  it('says so when the run used the stack', async () => {
    mounted = await mount(<AuctionCard data={{ ...data, auction: null }} />);
    expect(mounted.container.textContent).toContain('merit-order stack');
  });
});
