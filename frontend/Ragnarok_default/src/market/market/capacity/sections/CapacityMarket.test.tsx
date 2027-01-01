import React, { useState } from 'react';
import { afterEach, beforeEach, expect, test } from '@jest/globals';
import { createRoot, Root } from 'react-dom/client';
import { act } from 'react-dom/test-utils';
import { CapacityMarketConfig, CapacityMarketResult, RetirementConfig, RetirementResult, WorkbookModel } from 'app/types';
import { defaultCapacityMarketConfig } from 'market/market/capacity/logic/settings';
import { defaultRetirementConfig } from 'app/retirement/logic/config';
import { RetirementCard } from 'app/retirement/cards/RetirementCard';
import { RetirementSection } from 'app/retirement/sections/Retirement';
import { CapacityMarketCard } from '../cards/CapacityMarketCard';
import { CapacityMarketSection } from './CapacityMarket';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let host: HTMLDivElement;
let root: Root;
beforeEach(() => { host = document.createElement('div'); document.body.appendChild(host); root = createRoot(host); });
afterEach(() => { act(() => root.unmount()); host.remove(); });

const click = (text: string) => act(() => {
  Array.from(host.querySelectorAll('button')).find((b) => b.textContent === text)!.dispatchEvent(new MouseEvent('click', { bubbles: true }));
});
const type = (label: string, value: string) => act(() => {
  const field = host.querySelector(`[aria-label="${label}"]`) as HTMLInputElement | HTMLTextAreaElement;
  const proto = field.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
  Object.getOwnPropertyDescriptor(proto, 'value')!.set!.call(field, value);
  field.dispatchEvent(new Event('input', { bubbles: true }));
});

test('the capacity market: every setting is reached and blank stays blank', () => {
  let last: CapacityMarketConfig = defaultCapacityMarketConfig();
  function Page() {
    const [config, setConfig] = useState(last);
    last = config;
    return <CapacityMarketSection capacityMarketConfig={config} onCapacityMarketConfigChange={setConfig} model={{ carriers: [{ name: 'coal' }, { name: 'gas' }] } as unknown as WorkbookModel} />;
  }
  act(() => root.render(<Page />));
  click('On');
  type('Margin over the highest load (%)', '15');
  type('Price of missing capacity (per MW and year)', '100000');
  click('Add carrier');
  type('Credit 1 (%)', '90');
  expect(last).toEqual({ ...defaultCapacityMarketConfig(), enabled: true, marginPct: 15, shortfallPrice: 100000, credits: [{ carrier: 'coal', credit: 0.9 }] });
  type('Price of missing capacity (per MW and year)', '');
  expect(last.shortfallPrice).toBeNull();
  click('MW');
  type('Credited capacity (MW)', '500');
  expect([last.requirement, last.requirementMw]).toEqual(['mw', 500]);
  click('Reliability target of the chain');
  expect(host.textContent).not.toContain('Price of missing capacity');
  click('Fixed payment');
  type('Payment (per credited MW and year)', '20000');
  expect([last.mode, last.payment]).toEqual(['fixed', 20000]);
  click('Remove');
  expect(last.credits).toEqual([]);
});

test('retirement: a rule keeps what is typed, with a comma in a value', () => {
  let last: RetirementConfig = defaultRetirementConfig();
  function Page() {
    const [config, setConfig] = useState(last);
    last = config;
    return <RetirementSection retirementConfig={config} onRetirementConfigChange={setConfig} />;
  }
  act(() => root.render(<Page />));
  click('On');
  click('Add rule');
  type('Values, rule 1', 'coal, old\ngas\n');
  click('Whole units');
  expect(last).toEqual({ enabled: true, units: 'selected', wholeUnits: true, rules: [{ component: 'generators', column: 'carrier', values: ['coal, old', 'gas'] }] });
  click('Add rule');
  click('Remove');
  expect((host.querySelector('[aria-label="Values, rule 1"]') as HTMLTextAreaElement).value).toBe('');
  click('All with a stated cost');
  expect(last.units).toBe('all');
});

test('every closing has a row of its own, by the choice of the run or by age', () => {
  const closing = { component: 'generators', carrier: 'gas', fixedCostPerMwYear: 1000 };
  const totals = { beforeMw: 0, keptMw: 0, retiredMw: 0, fixedCostKept: 0, fixedCostSaved: 0, sunkCostPerYear: 0 };
  const data: RetirementResult = {
    rows: [], left: [], years: 1, wholeUnits: false, totals, note: 'by age', from: null,
    closings: [{ ...closing, name: 'old', year: 2035, rule: 'age', mw: 35, fixedCostEnds: 35000 }, { ...closing, name: 'dear', year: null, rule: 'economics', mw: 2, fixedCostEnds: 2000 }],
  };
  act(() => root.render(<RetirementCard currencySymbol="$" data={data} />));
  const rows = Array.from(document.querySelectorAll('table[aria-label="Closed units"] tbody tr')).map((r) => Array.from(r.children).map((d) => d.textContent));
  expect(rows).toEqual([['old', 'generators', 'gas', '2035', 'Age', '35', '1,000', '35,000'], ['dear', 'generators', 'gas', 'Modelled period', 'Economics', '2', '1,000', '2,000']]);
});

test('the cards say what retired, the price and that a payment is no cost', () => {
  const retired: RetirementResult = {
    rows: [{ component: 'generators', name: 'old', carrier: 'gas', beforeMw: 100, keptMw: 65, retiredMw: 35, minimumMw: 0, unitMw: null, fixedCostPerMwYear: 1000, costColumn: 'retirement_fixed_cost', fixedCostKept: 65000, fixedCostSaved: 35000, sunkCostPerYear: 7 }],
    left: [{ component: 'generators', name: 'base', reason: 'no cost is stated' }], years: 1, wholeUnits: false,
    totals: { beforeMw: 100, keptMw: 65, retiredMw: 35, fixedCostKept: 65000, fixedCostSaved: 35000, sunkCostPerYear: 7 }, note: 'Not a year of closure.', from: 'LT',
  };
  const market: CapacityMarketResult = {
    mode: 'clearing', requirementType: 'peak', price: null, priceReason: 'Whole units have no price.', peakMw: 150, marginPct: 10, requirementMw: 165, creditedMw: 165, shortfallMw: 0, shortfallPrice: null,
    shortfallCostRun: 0, years: 1, rows: [{ component: 'generators', name: 'old', carrier: 'gas', capacityMw: 65, credit: 1, creditPerMw: 1, creditedMw: 65, sized: true, incomePerYear: null, incomeRun: null }],
    left: [], paidPerYear: null, paidRun: null, from: null,
  };
  act(() => root.render(<><RetirementCard currencySymbol="$" data={retired} /><CapacityMarketCard currencySymbol="$" data={market} /></>));
  for (const text of ['35 MW', 'Not a year of closure.', 'Decided by LT', 'no cost is stated', 'Whole units have no price.', 'highest load 150 MW + 10 %', 'not in the system cost']) expect(host.textContent).toContain(text);
});
