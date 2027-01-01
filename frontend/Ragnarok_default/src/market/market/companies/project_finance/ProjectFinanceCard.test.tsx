/** ProjectFinanceCard: what is asked, the table by policy, the path of each instrument, and a named missing value. */
import React from 'react';
import { afterEach, beforeEach, expect, it } from '@jest/globals';
import { button, click, mount, setValue, settle, stubFetch, type Mounted } from 'app/testing/dom';
import type { FormulaRegistry } from 'app/market_cards/formulas';
import type { FinanceNumbers, FromRisk, PolicyComparison, PolicyStep } from './api';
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

const registry: FormulaRegistry = {
  kinds: { assumption: 'a simplification of this model', definition: 'true by definition' }, seen: { opened: 'the text was read' },
  formulas: [
    { id: 'shortfall_chance', name: 'Chance of a shortfall', formula: 'PHI(-(1 - 1/DSCR) / cv)', says: 'CFADS below the debt service.', kind: 'assumption', symbols: '', references: [], no_reference: 'Follows from a normal CFADS.' },
    { id: 'cfd', name: 'CfD', formula: '(P_strike - SMP) * Q', says: 'The buyer pays the difference.', kind: 'definition', symbols: '', no_reference: null,
      references: [{ authors: 'A. Body', year: 2020, title: 'A contract', in: 'Publisher', doi: null, url: 'https://example.org/cfd', seen: 'opened', supports: 'The payment.' }] },
    { id: 'foreign_rate', name: 'Foreign capital', formula: 'r', says: 'Not used here.', kind: 'definition', symbols: '', references: [], no_reference: 'x' },
  ],
};
const risk = (cv: number): FromRisk => ({ cv, shortfall_chance: 0.1, accepted_shortfall: null, default_rate: 0.05, spread: 0.03, market_loan_rate: 0.06, dscr: 1.5 });
const pays = { rate: 0.02, missing: null, total_with_risk_price: 294 };
const risky: PolicyComparison = {
  ...answer, against: 'REC',
  projects: [{
    ...answer.projects[0], base: { ...numbers(63.5, 0.07), loan_rate: 0.06, lowest_dscr: 1.5 }, base_from_risk: risk(0.25), formulas: ['shortfall_chance'],
    base_who_pays: { ...pays, items: [{ item: 'rec_payment', payer: 'State', value: 290 }], total: 290, total_with_risk_price: 290 },
    policies: [{
      ...answer.projects[0].policies[0], policy: 'CfD', from_risk: risk(0), formulas: ['shortfall_chance', 'cfd'],
      who_pays: { ...pays, items: [{ item: 'cfd', payer: 'State', value: 294 }, { item: 'avoided_rec_payment', payer: 'State', value: -290 }], total: 4, total_with_risk_price: 4 },
    }],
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
  const calls = stubFetch((url) => ({ json: url.endsWith('/formulas') ? registry : answer }));
  const root = await ask();
  expect(calls[0].url).toContain('/api/market/project-finance/compare');
  expect(calls[0].body).toMatchObject({ year: 2030, actor: null, against: '' });
  expect(localStorage.getItem('ui:market:project-finance')).toContain('2030');
  expect(root.textContent).toContain('No policy7.00%63.5060.0060.00%debt share-');
  expect(root.textContent).toContain('100 (with price of risk 250)');
  expect(root.textContent).toContain('GuaranteeLoan rate 5.00% → 4.00%0.00 pp-0.40 pp-2.50');
  await setValue(root.querySelector('select'), 'K1');
  expect(root.textContent).toContain('Investment subsidyNet investment 1,000.00 currency/MW → 900.00 currency/MW0.00 pp0.00 pp-5.80');
  expect(root.textContent).toContain('Acting on each other0.00 pp+0.20');
  expect(root.textContent).toContain('Not part of project finance: Grid money.');
});

it('says which return of equity a policy states, and what one from risk follows from', async () => {
  const project = answer.projects[0];
  const stated = { ...project.policies[0], policy: 'K3', together: step([{ item: 'equity_return', from: 0.09, to: 0.05, change: -0.04, unit: '0-1' }], -0.01, -5) };
  const side = { equity_return: 0.13, risk_free_rate: 0.03, loan_base_rate: 0.02, equity_risk_price: 0.5, equity_volatility: 0.2, years: 'first' as const };
  const policies = [stated, { ...project.policies[1], equity_risk: { ...side, equity_return: 0.08, equity_volatility: 0.1 } }];
  stubFetch((url) => ({ json: url.endsWith('/formulas') ? registry : { ...answer, projects: [{ ...project, policies }] } }));
  const root = await ask();
  expect(root.textContent).toContain('Required return of equity 9.00%, 5.00% set by K3, so a part of the difference comes from that.');
  expect(root.textContent).not.toContain('Volatility of equity');
  await setValue(root.querySelector('select'), 'K1');
  expect(root.textContent).toContain('Volatility of equity-10.00% (first operating year)');
  expect(root.textContent).toContain('Base rate of the loan-2.00%Risk-free rate of equity-3.00%');
  expect(root.textContent).toContain('Required return of equity9.00% (stated)8.00%');
});

it('shows which value is missing', async () => {
  stubFetch(() => ({ status: 422, json: { detail: 'RAGNAROK_SimFinance, row 1: tax_rate is blank' } }));
  expect((await ask()).querySelector('[role="alert"]')?.textContent).toBe('RAGNAROK_SimFinance, row 1: tax_rate is blank');
});

it('shows the steps from risk, who pays, and the formulas with their sources', async () => {
  localStorage.setItem('ui:market:project-finance', JSON.stringify({ year: '', actor: '', against: 'REC' }));
  const calls = stubFetch((url) => ({ json: url.endsWith('/formulas') ? registry : risky }));
  const root = await ask();
  await settle();
  expect(calls[0].body).toMatchObject({ against: 'REC' });
  expect(root.textContent).toContain('Volatility of CFADS (cv)25.00%0.00%');
  expect(root.textContent).toContain('Chance of a shortfalli10.00%10.00%');
  expect(root.textContent).toContain('CfDiState-294');
  expect(root.textContent).toContain('REC payment avoidedState--290');
  expect(root.textContent).toContain('Total2904');
  expect(root.textContent).toContain('CfDi(P_strike - SMP) * QDefinition');
  expect(root.textContent).not.toContain('Foreign capital');
  await click(root.querySelector('button[aria-label="About CfD"]'));
  expect(root.querySelector('[role="group"]')?.textContent).toContain('Definition: true by definition.The buyer pays the difference.A. Body (2020). A contract. Publisher. The payment. [opened: the text was read]');
  expect(root.querySelector('[role="group"] a')?.getAttribute('href')).toBe('https://example.org/cfd');
  await click(root.querySelector('button[aria-label="About Chance of a shortfall"]'));
  expect(root.textContent).toContain('No reference found. Follows from a normal CFADS.');
});

it('keeps the result where the formulas cannot be read, and says so', async () => {
  stubFetch((url) => (url.endsWith('/formulas') ? { status: 500, json: { detail: 'broken' } } : { json: answer }));
  const root = await ask();
  await settle();
  expect(root.textContent).toContain('No policy7.00%');
  expect(root.querySelector('[role="status"]')?.textContent).toBe('The formulas could not be read: broken');
});

it('shows what carbon costs by year where the policy has more than a price', async () => {
  const year = { year: 2030, price: 20, floor: 30, allowance_price: 20, top_up: 10, emissions_t: 5, free_t: 2.5, sells_surplus: false, cost: 75 };
  const project = answer.projects[0];
  const carbon = { ...answer, projects: [{ ...project, policies: [{ ...project.policies[0], carbon: [year, { ...year, year: 2031, floor: null, top_up: 0, cost: 50 }] }] }] };
  stubFetch((url) => ({ json: url.endsWith('/formulas') ? registry : carbon }));
  const root = await ask();
  expect(root.textContent).toContain('Carbon by year, K2');
  expect(root.textContent).toContain('203020.0030.0010.005.02.575');
  expect(root.textContent).toContain('203120.00-0.005.02.550');
  expect(root.textContent).toContain('Free allowances that are left lapse.');
});

it('treats an emptied year field as not set, never 0', async () => {
  mounted = await mount(<ProjectFinanceCard />);
  const root = mounted.container;
  const input = root.querySelector<HTMLInputElement>('input[type="number"]');
  await setValue(input, '2030');
  expect(button(root, 'Compare policies')?.disabled).toBe(false);
  await setValue(input, '');
  expect(input?.value).toBe('');
  expect(button(root, 'Compare policies')?.disabled).toBe(true);
  expect(JSON.parse(localStorage.getItem('ui:market:project-finance') ?? '{}').year).toBe('');
});
