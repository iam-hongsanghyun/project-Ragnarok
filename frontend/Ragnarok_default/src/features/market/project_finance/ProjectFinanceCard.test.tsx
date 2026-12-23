/** ProjectFinanceCard: what is asked, the table by policy, the path of each instrument, and a named missing value. */
import React from 'react';
import { afterEach, beforeEach, expect, it } from '@jest/globals';
import { button, click, mount, setValue, settle, stubFetch, type Mounted } from 'shared/testing/dom';
import type { FinanceNumbers, PolicyComparison, PolicyStep } from './api';
import { ProjectFinanceCard } from './ProjectFinanceCard';

const numbers = (needed: number, wacc: number): FinanceNumbers => ({
  needed_price: needed, expected_price: 60, wacc_after_tax: wacc, debt_share: 0.6, debt_limited_by: 'share', yearly_cost: 1,
});
const step = (items: PolicyStep['items'], wacc: number, needed: number): PolicyStep => ({
  items, results: { wacc_after_tax: { from: 0.07, to: 0.07 + wacc, change: wacc }, needed_price: { from: 63.5, to: 63.5 + needed, change: needed }, debt_share: { from: 0.6, to: 0.6, change: 0 } },
});
const rate = { item: 'loan_rate', from: 0.05, to: 0.04, change: -0.01, unit: '0-1' };
const cost = { item: 'net_investment', from: 1000, to: 900, change: -100, unit: 'currency/MW' };
const answer: PolicyComparison = {
  year: 2030, money: { terms: 'real' },
  projects: [{
    project: 'pv', actor: 'Sun', equity_return: 0.09, base: numbers(63.5, 0.07),
    policies: [
      { policy: 'K2', numbers: numbers(61, 0.066), public_money: { guarantee_mean_loss: 100, guarantee_with_risk_price: 250 }, alone: [{ instrument: 'guarantee', ...step([rate], -0.004, -2.5) }], together: step([rate], -0.004, -2.5), interaction: {}, not_used_here: [], notes: [] },
      { policy: 'K1', numbers: numbers(56.2, 0.066), public_money: { subsidy: 100, interest_support: 30 }, alone: [{ instrument: 'investment_subsidy', ...step([cost], 0, -5.8) }, { instrument: 'interest_support', ...step([rate], -0.004, -1.7) }], together: step([cost, rate], -0.004, -7.3), interaction: { wacc_after_tax: 0, needed_price: 0.2 }, not_used_here: ['grid_money'], notes: [] },
    ],
  }],
};

let mounted: Mounted | null = null;
beforeEach(() => localStorage.clear());
afterEach(async () => { await mounted?.unmount(); mounted = null; });

const ask = async (): Promise<HTMLElement> => {
  mounted = await mount(<ProjectFinanceCard />);
  const root = mounted.container;
  expect(button(root, 'Compare policies')?.disabled).toBe(true);
  await setValue(root.querySelector('input[type="number"]'), '2030');
  await click(button(root, 'Compare policies'));
  await settle();
  await settle();
  return root;
};

it('compares all policies and shows the path of each instrument', async () => {
  const calls = stubFetch(() => ({ json: answer }));
  const root = await ask();
  expect(calls[0].url).toContain('/api/market/project-finance/compare');
  expect(calls[0].body).toMatchObject({ year: 2030, actor: null });
  expect(localStorage.getItem('ui:market:project-finance')).toContain('2030');
  expect(root.textContent).toContain('No policy7.00%63.5060.0060.00%debt share-');
  expect(root.textContent).toContain('100 (with price of risk 250)');
  expect(root.textContent).toContain('GuaranteeLoan rate 5.00% → 4.00%0.00 pp-0.40 pp-2.50');
  await setValue(root.querySelector('select'), 'K1');
  expect(root.textContent).toContain('Investment subsidyNet investment 1,000.00 currency/MW → 900.00 currency/MW0.00 pp0.00 pp-5.80');
  expect(root.textContent).toContain('Acting on each other0.00 pp+0.20');
  expect(root.textContent).toContain('Not part of project finance: Grid money.');
});

it('shows which value is missing', async () => {
  stubFetch(() => ({ status: 422, json: { detail: 'RAGNAROK_SimFinance, row 1: tax_rate is blank' } }));
  expect((await ask()).querySelector('[role="alert"]')?.textContent).toBe('RAGNAROK_SimFinance, row 1: tax_rate is blank');
});
