/** FlexibilityValue: what is sent, that a reason is shown, and the table. */
import React from 'react';
import { afterEach, beforeEach, expect, it, jest } from '@jest/globals';
import { flexibilityValue, storedRunNames, type FlexibilityBill, type FlexibilityResult } from 'results/analysis/contracts/procurement/api';
import { button, click, mount, setValue, settle, type Mounted } from 'app/testing/dom';
import { FlexibilityValue } from './FlexibilityValue';

jest.mock('results/analysis/contracts/procurement/api');
const work = jest.mocked(flexibilityValue);

const bill = (totalCost: number, more: Partial<FlexibilityBill> = {}): FlexibilityBill => ({
  energyMWh: 50, energyCost: totalCost, contractCost: 0, unmatchedCost: 0, flexibilityCost: 0, totalCost, averageCost: 1, peakMW: 20, notServedMWh: 0, movedMWh: 0, ...more,
});
const answer: FlexibilityResult = {
  run: 'still', currency: 'EUR ', buys: ['job'], hours: 2, notes: ['The buyer knows all prices.'],
  system: { without: { totalCost: 9000, averagePrice: 50 }, with: { totalCost: 8400, averagePrice: 48 }, value: 600 },
  cases: [
    { price: 'single', form: 'spot', without: bill(3400), with: bill(3400), value: 0, valuePct: 0, valueAtLmp: -20 },
    { price: 'lmp', form: 'matched', without: bill(3400, { matchedByHour: 0.2 }), with: bill(2900, { matchedByHour: 0.4 }), value: 500, valuePct: 14.7 },
  ],
  series: [{ snapshot: 'a', without: 20, 'single:spot': 20, 'lmp:matched': 10 }, { snapshot: 'b', without: 10, 'single:spot': 10, 'lmp:matched': 20 }],
};

let mounted: Mounted | null = null;
beforeEach(() => { localStorage.clear(); jest.mocked(storedRunNames).mockResolvedValue(['still', 'used']); });
afterEach(async () => { await mounted?.unmount(); mounted = null; jest.resetAllMocks(); });

const show = async (): Promise<HTMLElement> => {
  mounted = await mount(<FlexibilityValue />);
  await settle();
  return mounted.container;
};

it('sends the runs and the contract, and shows the value by price and form', async () => {
  work.mockResolvedValue(answer);
  const root = await show();
  expect(button(root, 'Work out the value')?.disabled).toBe(true);
  const [run, other] = Array.from(root.querySelectorAll('select'));
  await setValue(run, 'still');
  await setValue(other, 'used');
  const [ppa, matching] = Array.from(root.querySelectorAll<HTMLInputElement>('input[type="checkbox"]'));
  await click(ppa);
  await click(matching);
  expect(button(root, 'Work out the value')?.disabled).toBe(true);
  expect(root.textContent).toContain('Enter the contract price, the size, what is paid for excess output, the price of unmatched energy.');
  const numbers = Array.from(root.querySelectorAll<HTMLInputElement>('input[type="number"]'));
  for (const [i, value] of ['45', '20', '80', '5'].entries()) await setValue(numbers[i], value);
  await click(button(root, 'Work out the value'));
  await settle();
  expect(work.mock.calls[0][0]).toEqual({
    run: 'still', compareRun: 'used', loads: [], contract: { strike: 45, mw: 20, generator: '', excessShare: 0.8, unmatchedPrice: 5 },
  });
  const text = root.textContent ?? '';
  expect(text).toContain('Value to the systemEUR 600');
  expect(text).toContain('Price of each busHourly matchingEUR 3,400EUR 2,900EUR 50014.7%20.0%40.0%');
  expect(text).toContain('saves -EUR 20 at the prices of the buses');
});

it('shows why it cannot be worked out, and sends no contract when none is ticked', async () => {
  work.mockRejectedValue(new Error('This run has no prices'));
  const root = await show();
  await setValue(root.querySelector('select') as HTMLSelectElement, 'used');
  await click(button(root, 'Work out the value'));
  await settle();
  expect(work.mock.calls[0][0].contract).toMatchObject({ strike: null, mw: null, excessShare: null, unmatchedPrice: null });
  expect(root.textContent).toContain('This run has no prices');
});
