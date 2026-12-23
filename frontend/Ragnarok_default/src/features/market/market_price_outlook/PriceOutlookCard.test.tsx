/** The outlook card: days are asked for and never chosen, edits go to the sheet, and the result shows price, who sets it, projects and notes. */
import React from 'react';
import { afterEach, beforeEach, expect, it, jest } from '@jest/globals';
import { button, click, mount, setValue, settle, stubFetch, type Mounted } from 'shared/testing/dom';
import type { PriceOutlook } from './api';
import { DAYS, PriceOutlookCard, yearsOf } from './PriceOutlookCard';

const found: PriceOutlook = {
  decided: 2030, policy: '', seconds: 1, notes: ['price outlook: a remark'],
  projects: [{ project: 'wind_n', actor: 'Entrant', start_year: 2032, needed_price: 45.785, expected_price: 60, buildable_mw: 50 }],
  years: [{
    year: 2032, projects: ['wind_n'], days: 2, shortage_mwh: 0,
    prices: [{ place: null, mean: 60, lowest: 40, highest: 80, hours: 48 }],
    by_time: [{ place: null, time: '00:00', mean: 41 }, { place: null, time: '12:00', mean: 79 }],
    set_by: [{ place: null, asset: 'coal', carrier: 'coal', hours: 24, share: 0.5, mean: 40 }, { place: null, asset: '', carrier: '', hours: 24, share: 0.5, mean: 80 }],
    technologies: [{ carrier: 'coal', mw: 300, available_mwh: 14400, sold_mwh: 13423, output_mwh: 9587, sold_share: 0.932, curtailed_share: null }],
  }],
};

let mounted: Mounted | null = null;
beforeEach(() => localStorage.clear());
afterEach(async () => { await mounted?.unmount(); mounted = null; });

const show = async (rows: object[]) => {
  const edit = jest.fn(async () => undefined);
  mounted = await mount(<PriceOutlookCard model={{ [DAYS]: rows }} onEdit={edit} />);
  const field = (label: string) => Array.from(mounted!.container.querySelectorAll('label')).find((l) => l.textContent?.startsWith(label))?.querySelector('input') ?? null;
  return { root: mounted.container, edit, field };
};

it('asks for the days and writes what is stated to the sheet', async () => {
  const { root, edit, field } = await show([]);
  await setValue(field('Year of the decision'), '2030');
  expect(root.textContent).toContain('No days are stated.');
  expect(button(root, 'Show the expected price')?.disabled).toBe(true);
  expect(button(root, 'Add period')?.disabled).toBe(true);
  await setValue(field('From (MM-DD)'), '01-10');
  await setValue(field('To (MM-DD)'), '01-12');
  await setValue(field('Each day stands for'), '30');
  await click(button(root, 'Add period'));
  expect(edit).toHaveBeenLastCalledWith(DAYS, [{ op: 'addRow', values: { from: '01-10', to: '01-12', weight: 30 } }]);
  await click(button(root, 'Use every day'));
  expect(edit).toHaveBeenLastCalledWith(DAYS, [{ op: 'addRow', values: { weight: 1 } }]);
});

it('shows price, who sets it, technologies, projects and notes', async () => {
  const calls = stubFetch(() => ({ json: found }));
  const { root, field } = await show([{ weight: 1 }]);
  expect(root.textContent).toContain('Every day that has snapshots');
  expect(button(root, 'Add period')).toBeNull();
  await setValue(field('Year of the decision'), '2030');
  await click(button(root, 'Show the expected price'));
  await settle();
  expect(calls[0].url).toContain('/api/market/price-outlook');
  expect(calls[0].body).toMatchObject({ year: 2030, years: [] });
  expect(root.textContent).toContain('wind_nEntrant203245.7960');
  expect(root.textContent).toContain('All places6040804179');
  expect(root.textContent).toContain('coalcoal50.0 %40');
  expect(root.textContent).toContain('Storage, reserve or grid50.0 %80');
  expect(root.textContent).toContain('coal30013,42393.2 %-');
  expect(root.textContent).toContain('price outlook: a remark');
  expect(localStorage.getItem('ui:market:price-outlook')).toContain('2030');
});

it('shows which value is missing', async () => {
  stubFetch(() => ({ status: 422, json: { detail: 'RAGNAROK_SimMarket: price_rule is not stated' } }));
  const { root, field } = await show([{ from: '01-01', to: '01-02', weight: 1 }]);
  await setValue(field('Year of the decision'), '2030');
  await click(button(root, 'Show the expected price'));
  await settle();
  expect(root.querySelector('[role="alert"]')?.textContent).toBe('RAGNAROK_SimMarket: price_rule is not stated');
});

it('reads years', () => {
  expect(yearsOf('2032, 2035')).toEqual([2032, 2035]);
  expect(yearsOf('')).toEqual([]);
  expect(yearsOf('soon')).toBeNull();
});
