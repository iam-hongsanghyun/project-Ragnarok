/** The Fuel contracts section (edit, save, refusal, check) and the results card. */
import React from 'react';
import { afterEach, describe, expect, it, jest } from '@jest/globals';
import { checkFuelContracts, saveFuelContracts } from 'features/modules/fuel_costs/api';
import { FuelContractsCard } from 'features/modules/fuel_costs/cards/FuelContractsCard';
import { contractsOf, FuelContractsSection } from 'features/modules/fuel_costs/sections/FuelContracts';
import type { FuelContractResult, WorkbookModel } from 'lib/types';
import { button, click, mount, setValue, type Mounted } from 'shared/testing/dom';

jest.mock('features/modules/fuel_costs/api');
const mockSave = jest.mocked(saveFuelContracts);
const mockCheck = jest.mocked(checkFuelContracts);

const MODEL = {
  carriers: [{ name: 'gas' }], RAGNAROK_FuelContracts: [{ name: 'LNG', carrier: 'gas', price: 15, take_or_pay: 80, beyond: 'none' }],
} as unknown as WorkbookModel;

let mounted: Mounted | null = null;
afterEach(async () => { await mounted?.unmount(); mounted = null; jest.resetAllMocks(); });
const field = (label: string) => mounted!.container.querySelector<HTMLInputElement>(`[aria-label="${label}"]`);

describe('FuelContractsSection', () => {
  it('shows the contracts of the project and saves the changed sheet between a push and a reload of the model', async () => {
    const calls: string[] = [];
    mockSave.mockImplementation(async (contracts) => { calls.push('save'); return { contracts }; });
    mounted = await mount(<FuelContractsSection model={MODEL} onSessionSync={async () => { calls.push('sync'); }} onSessionReload={async () => { calls.push('reload'); }} />);
    expect(field('Price (currency/MWh fuel), row 1')!.value).toBe('15');
    expect(field('Beyond the contracts, row 1')!.value).toBe('none');
    expect(button(mounted.container, 'Save')!.disabled).toBe(true);
    await setValue(field('Quantity (MWh fuel/year), row 1'), '100.5');
    await click(button(mounted.container, 'Save'));
    expect(calls).toEqual(['sync', 'save', 'reload']);
    expect(mockSave.mock.calls[0][0]).toEqual([{ name: 'LNG', carrier: 'gas', price: 15, quantity: 100.5, take_or_pay: 80, beyond: 'none' }]);
  });

  it('keeps the draft and shows the reason when the server refuses a row', async () => {
    mockSave.mockRejectedValue(new Error('take_or_pay 80 is above quantity 5'));
    mounted = await mount(<FuelContractsSection model={MODEL} />);
    await setValue(field('Quantity (MWh fuel/year), row 1'), '5');
    await click(button(mounted.container, 'Save'));
    expect(mounted.container.querySelector('[role="alert"]')?.textContent).toContain('above quantity 5');
    expect(field('Quantity (MWh fuel/year), row 1')!.value).toBe('5');
  });

  it('shows the quantities of a run, or why there is none', async () => {
    mockCheck.mockResolvedValueOnce({ contracts: [], problem: null, quantities: [{ name: 'LNG', carrier: 'gas', year: 2030, quantity: null, takeOrPay: 40 }] });
    mounted = await mount(<FuelContractsSection model={MODEL} />);
    await click(button(mounted.container, 'Show what a run uses'));
    expect(Array.from(mounted.container.querySelectorAll('[data-preview] tbody td')).map((c) => c.textContent)).toEqual(['LNG', 'gas', '2030', '—', '40']);
    mockCheck.mockResolvedValueOnce({ contracts: [], problem: "'gas' has no market price" });
    await click(button(mounted.container, 'Show what a run uses'));
    expect(mounted.container.querySelector('[role="alert"]')?.textContent).toContain('no market price');
    expect(mounted.container.querySelector('[data-preview]')).toBeNull();
  });

  it('leaves blank cells out, so a quantity nobody stated is never sent as 0', () => {
    expect(contractsOf([{ name: 'LNG', carrier: 'gas', price: '15', quantity: ' ' }, {}])).toEqual([{ name: 'LNG', carrier: 'gas', price: 15 }]);
  });
});

describe('FuelContractsCard', () => {
  it('prints the unused fuel, its payment, the shadow prices and the fuel by source', async () => {
    const contract: FuelContractResult = {
      name: 'LNG', carrier: 'gas', year: 2030, price: 25, transportPrice: 0, unusedPrice: 25, beyond: 'spot', quantity: null, takeOrPay: 100, taken: 60, unused: 40,
      binding: false, fuelCost: 1500, transportCost: 0, takeOrPayCost: 1000, cost: 2500, shadowPrice: null, shadowPriceWindows: [], takePrice: 25, takePriceWindows: [],
    };
    const window = { start: 'a', end: 'b' };
    mounted = await mount(<FuelContractsCard currencySymbol="$" data={{
      definition: 'Units.', complete: false,
      contracts: [contract, { ...contract, name: 'Pipe', quantity: 70, takeOrPay: null, takePrice: null, shadowPriceWindows: [{ ...window, price: 1 }, { ...window, price: 3 }] }],
      fuels: [{ carrier: 'gas', year: 2030, burnt: 130, fromContracts: 120, spot: 10, spotCost: 300, contractCost: 3000, takeOrPayCost: 1000, cost: 4300, atMarketPrice: 3900, averagePrice: null }],
    }} />);
    const cells = (table: string) => Array.from(mounted!.container.querySelectorAll(`[data-table="${table}"] tbody tr`)).map((r) => Array.from(r.children).map((c) => c.textContent));
    expect(cells('contracts')).toEqual([
      ['LNG', 'gas', '2030', '60', 'no maximum', '100', '40', '1,000', '2,500', '—', '25'],
      ['Pipe', 'gas', '2030', '60', '70', '—', '—', '—', '2,500', '1 to 3 by window', '—'],
    ]);
    expect(cells('fuels')[0]).toEqual(['gas', '2030', '130', '120', '10', '4,300', '3,900', '—']);
    expect(mounted.container.querySelector('[role="note"]')?.textContent).toContain('solved hours only');
  });
});
