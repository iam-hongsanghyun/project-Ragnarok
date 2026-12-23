/** WayComparisonCard: which runs are asked for, the totals and one year, what the differences mean, and a named fault. */
import React from 'react';
import { afterEach, beforeEach, expect, it } from '@jest/globals';
import { button, click, mount, setValue, settle, stubFetch, type Mounted } from 'shared/testing/dom';
import type { WayComparison, YearFigures } from './api';
import { WayComparisonCard } from './WayComparisonCard';

const figures = (cost: number, price: number, wind: number): YearFigures => ({ system_cost: cost, price, capacity_mw: { wind }, generation_mwh: { wind: wind * 10 } });
const answer: WayComparison = {
  years: [2030, 2031],
  ways: {
    whole: { run: 'w', meaning: '', policy: '', years: { 2030: figures(100, 50, 10), 2031: figures(110, 51, 10) }, total: { system_cost: 210 } },
    yearly: { run: 'y', meaning: '', policy: '', years: { 2030: figures(105, 50, 50), 2031: figures(115.5, 40, 50) }, total: { system_cost: 220.5 } },
  },
  differences: {
    foresight: { of: 'yearly', less: 'whole', meaning: 'What it costs not to know the future', years: { 2030: figures(5, 0, 40), 2031: figures(5.5, -11, 40) }, total: { system_cost: 10.5 } },
  },
  measures: { system_cost: { unit: 'currency', meaning: 'all of it' }, price: { unit: 'currency/MWh', meaning: 'mean' }, curtailment_mwh: { unit: 'MWh', meaning: 'lost' } },
  notes: ['The effects are switched on in this order'],
};

let mounted: Mounted | null = null;
beforeEach(() => localStorage.clear());
afterEach(async () => { await mounted?.unmount(); mounted = null; });

const ask = async (): Promise<HTMLElement> => {
  mounted = await mount(<WayComparisonCard />);
  const root = mounted.container;
  await setValue(root.querySelector('[aria-label="Run: All years at once"]'), 'run_w');
  expect(button(root, 'Compare')?.disabled).toBe(true);
  await setValue(root.querySelector('[aria-label="Run: Again every year"]'), 'run_y');
  await click(button(root, 'Compare'));
  await settle();
  await settle();
  return root;
};

it('shows the ways, their difference and what it means', async () => {
  const calls = stubFetch(() => ({ json: answer }));
  const root = await ask();
  expect(calls[0].url).toContain('/api/market/baseline/compare');
  expect(calls[0].body).toEqual({ whole: 'run_w', yearly: 'run_y', actors: '' });
  expect(localStorage.getItem('ui:market:way-comparison')).toContain('run_y');
  expect(root.textContent).toContain('System costcurrency210220.5+10.5');
  expect(root.textContent).not.toContain('Price, weighted by use');
  expect(root.textContent).not.toContain('Curtailment');
  expect(root.textContent).toContain('Not knowing the future: What it costs not to know the future.');
  expect(root.textContent).toContain('The effects are switched on in this order');
  await setValue(root.querySelector('select'), '2031');
  expect(root.textContent).toContain('System costcurrency110115.5+5.5');
  expect(root.textContent).toContain('Price, weighted by usecurrency/MWh5140-11');
  expect(root.textContent).toContain('windMW1050+40');
  expect(root.textContent).toContain('windMWh100500+400');
});

it('shows which value is missing', async () => {
  stubFetch(() => ({ status: 422, json: { detail: 'compare: the runs have no finished year in common' } }));
  expect((await ask()).querySelector('[role="alert"]')?.textContent).toBe('compare: the runs have no finished year in common');
});
