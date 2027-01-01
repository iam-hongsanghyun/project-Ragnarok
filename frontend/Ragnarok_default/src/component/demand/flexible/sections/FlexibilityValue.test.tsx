/** FlexibilityValue: what is sent, that a reason is shown, and the table. */
import React from 'react';
import { afterEach, beforeEach, expect, it, jest } from '@jest/globals';
import { flexibilityValue, storedRunNames, type FlexibilityBill, type FlexibilityResult } from '../valueApi';
import { button, click, mount, setValue, settle, type Mounted } from 'app/testing/dom';
import { FlexibilityValue } from './FlexibilityValue';

jest.mock('../valueApi');
const work = jest.mocked(flexibilityValue);

const bill = (totalCost: number): FlexibilityBill => ({
  energyMWh: 50, energyCost: totalCost, flexibilityCost: 0, totalCost, averageCost: 1, peakMW: 20, notServedMWh: 0, movedMWh: 0,
});
const answer: FlexibilityResult = {
  run: 'still', currency: 'EUR ', buys: ['job'], hours: 2, notes: ['The buyer knows all prices.'],
  system: { without: { totalCost: 9000, averagePrice: 50 }, with: { totalCost: 8400, averagePrice: 48 }, value: 600 },
  cases: [
    { price: 'single', without: bill(3400), with: bill(3400), value: 0, valuePct: 0, valueAtLmp: -20 },
    { price: 'lmp', without: bill(3400), with: bill(2900), value: 500, valuePct: 14.7 },
  ],
  series: [{ snapshot: 'a', without: 20, single: 20, lmp: 10 }, { snapshot: 'b', without: 10, single: 10, lmp: 20 }],
};

let mounted: Mounted | null = null;
beforeEach(() => { localStorage.clear(); jest.mocked(storedRunNames).mockResolvedValue(['still', 'used']); });
afterEach(async () => { await mounted?.unmount(); mounted = null; jest.resetAllMocks(); });

const show = async (): Promise<HTMLElement> => {
  mounted = await mount(<FlexibilityValue />);
  await settle();
  return mounted.container;
};

it('sends the runs, not the contract of an older project, which stays in the settings, and shows the value by price', async () => {
  work.mockResolvedValue(answer);
  localStorage.setItem('ui:procurement:flexibility', JSON.stringify({ run: '', compareRun: '', loads: '', ppa: true, strike: 45, mw: 20 }));
  const root = await show();
  expect(button(root, 'Work out the value')?.disabled).toBe(true);
  const [run, other] = Array.from(root.querySelectorAll('select'));
  await setValue(run, 'still');
  await setValue(other, 'used');
  await click(button(root, 'Work out the value'));
  await settle();
  expect(work.mock.calls[0][0]).toEqual({ run: 'still', compareRun: 'used', loads: [] });
  expect(JSON.parse(localStorage.getItem('ui:procurement:flexibility') ?? '{}')).toMatchObject({ run: 'still', strike: 45, mw: 20 });
  const text = root.textContent ?? '';
  expect(text).toContain('Value to the systemEUR 600');
  expect(text).toContain('Price of each busEUR 3,400EUR 2,900EUR 50014.7%');
  expect(text).toContain('saves -EUR 20 at the prices of the buses');
});

it('shows why it cannot be worked out', async () => {
  work.mockRejectedValue(new Error('This run has no prices'));
  const root = await show();
  await setValue(root.querySelector('select') as HTMLSelectElement, 'used');
  await click(button(root, 'Work out the value'));
  await settle();
  expect(root.textContent).toContain('This run has no prices');
});
