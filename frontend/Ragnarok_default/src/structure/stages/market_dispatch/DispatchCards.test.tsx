/** The dispatch cards: what is asked, costs, market against actual by unit, rules, shortage, a named missing value, and a day of a run. */
import React from 'react';
import { afterEach, beforeEach, expect, it, jest } from '@jest/globals';
import { button, click, mount, setValue, settle, stubFetch, type Mounted } from 'app/testing/dom';
import type { DayTables, TriedDay } from './api';
import { DayResult, unitDays } from './DayResult';
import { RunDispatchCard, TryDayCard } from './DispatchCards';

jest.mock('app/charts/echarts/useEChart', () => ({ useEChart: () => ({ current: null }) }));

const HOURS = ['2030-01-01 00:00', '2030-01-01 12:00'];
const tables: DayTables = {
  dispatch: [
    { asset: 'coal', snapshot: HOURS[0], market_mw: 260, mw: 200, cost: 40, refused_price_mw: 40, refused_grid_mw: 60 }, { asset: 'coal', snapshot: HOURS[1], market_mw: 300, mw: 200, cost: 40, refused_price_mw: 0, refused_grid_mw: 100 },
    { asset: 'gas1', snapshot: HOURS[0], market_mw: 0, mw: 60, cost: 80, commitment_cost: 500, rule: 'voltage' }, { asset: 'gas1', snapshot: HOURS[1], market_mw: 10, mw: 110, cost: 80, commitment_cost: 0 },
  ],
  prices: [{ name: 'smp', snapshot: HOURS[0], value: 40, set_by: 'coal' }, { name: 'smp', snapshot: HOURS[1], value: 80, set_by: 'gas1' }],
  shortage: [{ what: 'load', name: 'S', snapshot: HOURS[1], market: 0, actual: 12.5, unit: 'MW', value: 9000 }],
};
const cost = (total: number) => ({ energy: total, commitment: 0, shortage: 0, rules: 0, total });
const tried: TriedDay = { day: '2030-01-01', price_rule: 'uniform', tables, costs: { market: cost(278400), actual: cost(355200) }, rule_cost: 4800, notes: ['A remark.'] };

let mounted: Mounted | null = null;
beforeEach(() => localStorage.clear());
afterEach(async () => { await mounted?.unmount(); mounted = null; });

const ask = async (): Promise<HTMLElement> => {
  mounted = await mount(<TryDayCard />);
  const root = mounted.container;
  expect(button(root, 'Solve this day')?.disabled).toBe(true);
  await setValue(root.querySelector('input[type="date"]'), '2030-01-01');
  await click(button(root, 'Solve this day'));
  await settle();
  await settle();
  return root;
};

it('solves a day and shows the market against the actual dispatch', async () => {
  const calls = stubFetch(() => ({ json: tried }));
  const root = await ask();
  expect(calls[0].url).toContain('/api/market/dispatch');
  expect(calls[0].body).toMatchObject({ day: '2030-01-01', policy: '', compareRules: true });
  expect(localStorage.getItem('ui:market:dispatch-day')).toContain('2030-01-01');
  expect(root.textContent).toContain('Market schedule278,400000278,400');
  expect(root.textContent).toContain('Actual dispatch355,200000355,200');
  expect(root.textContent).toContain('The must-run rules add 4,800 to the actual day.');
  expect(root.textContent).toContain('coal280.0200.0-80.020.080.0-');
  expect(root.textContent).toContain('gas15.085.0+80.0--500voltage');
  expect(root.textContent).toContain('Set by coal, gas1.');
  expect(root.textContent).toContain('2030-01-01 12:00loadS0.012.5MW');
  expect(root.textContent).toContain('A remark.');
});

it('shows which value is missing', async () => {
  stubFetch(() => ({ status: 422, json: { detail: 'RAGNAROK_SimMarket: price_rule is blank' } }));
  expect((await ask()).querySelector('[role="alert"]')?.textContent).toBe('RAGNAROK_SimMarket: price_rule is blank');
});

it('shows a day of an optimised ST, which has no market schedule', async () => {
  const dispatch = tables.dispatch.map(({ market_mw: _none, refused_price_mw: _price, refused_grid_mw: _grid, ...r }) => ({ ...r, market_mw: null }));
  mounted = await mount(<DayResult tables={{ ...tables, dispatch }} />);
  expect(mounted.container.textContent).toContain('there is no market schedule without it');
  expect(mounted.container.querySelector('select')).toBeNull();
  expect(mounted.container.textContent).toContain('coal-200.0----');
});

it('reads every page of a day of a run', async () => {
  const calls = stubFetch((url: string) => {
    const query = new URL(url, 'http://x').searchParams;
    const rows = tables[query.get('table') as keyof DayTables] as object[];
    const offset = Number(query.get('offset'));
    return { json: { total: rows.length, offset, rows: rows.slice(offset, offset + 3) } };
  });
  const log = [{ stage: 'LT', start: '2030-01-01 00:00', end: '2030-12-31 12:00' }, { stage: 'ST', start: HOURS[0], end: HOURS[1] }];
  mounted = await mount(<RunDispatchCard run="a b" done={2} detail={{ log }} />);
  await settle();
  await settle();
  await settle();
  expect(calls.filter((c) => c.url.includes('table=dispatch'))).toHaveLength(2);
  expect(calls[0].url).toContain('/api/market/runs/a%20b/table?');
  expect(mounted.container.textContent).toContain('gas15.085.0+80.0--500voltage');
});

it('says when no day is simulated, and sums a unit', async () => {
  mounted = await mount(<RunDispatchCard run="r" done={0} detail={{ log: [] }} />);
  expect(mounted.container.textContent).toBe('No day is simulated yet.');
  expect(unitDays(tables.dispatch)[1]).toEqual({ asset: 'gas1', market: 5, actual: 85, onCost: 500, rules: ['voltage'], byPrice: null, byGrid: null });
});
