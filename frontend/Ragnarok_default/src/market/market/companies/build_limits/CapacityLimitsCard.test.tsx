/** The card of the limits: room used and left, edits of the sheet, and a new limit that the server checks. */
import React, { act } from 'react';
import { afterEach, beforeEach, expect, it, jest } from '@jest/globals';
import { button, click, mount, setValue, settle, stubFetch, type Mounted } from 'app/testing/dom';
import type { CapacityLimits, LimitRow } from './api';
import { CapacityLimitsCard, LIMITS } from './CapacityLimitsCard';

const none = { bus: null, region: null, from_year: null, to_year: null, source: null, wrong: null, remark: null, year: null, standing: null, building: null, waiting: null, left: null, tightest_year: null };
const rows: LimitRow[] = [
  { ...none, row: 1, kind: 'total', applies_to: 'all', bus: 'N', mw: 10000, year: 2030, standing: 5000, building: 700, waiting: 300, left: 4000, tightest_year: 2030 },
  { ...none, row: 2, kind: 'total', applies_to: 'solar', region: 'north', mw: 6000, from_year: 2035, year: 2035, standing: 0, building: 0, waiting: 0, left: 6000, tightest_year: 2035 },
  { ...none, row: 3, kind: 'building', applies_to: 'wind', mw: 200 },
  { ...none, row: 4, kind: 'total', applies_to: 'all', bus: 'X', mw: 1, wrong: 'bus X is not in buses' },
];
const found: CapacityLimits = { sheet: LIMITS, year: 2030, rows, notes: ['a note'], carriers: ['solar', 'wind'], buses: ['N', 'S'], regions: ['north'], region_hint: null };

let mounted: Mounted | null = null;
beforeEach(() => localStorage.clear());
afterEach(async () => { await mounted?.unmount(); mounted = null; });

const show = async (plan: () => { status?: number; json: unknown } = () => ({ json: { sheet: LIMITS, ops: [{ op: 'addRow', values: { mw: 1 } }], notes: [] } })) => {
  const calls = stubFetch((url: string) => (url.endsWith('/plan') ? plan() : { json: found }));
  const edit = jest.fn(async () => undefined);
  mounted = await mount(<CapacityLimitsCard model={{ [LIMITS]: rows }} onEdit={edit} settings={{ fromYear: 2030 }} saved={async () => undefined} />);
  await settle();
  const root = mounted.container;
  const at = (label: string) => (root.querySelector(`[aria-label="${label}"]`)
    ?? Array.from(root.querySelectorAll('label')).find((l) => l.querySelector('span')?.textContent === label)?.querySelector('input, select') ?? null) as HTMLInputElement | null;
  return { root, edit, calls, at };
};

it('shows what is used and left, a later year, a yearly limit and a wrong row', async () => {
  const { root, calls } = await show();
  expect(calls[0].body).toMatchObject({ year: 2030 });
  const lines = Array.from(root.querySelectorAll('tbody tr')).map((r) => r.textContent);
  expect(lines[0]).toContain('TotalAll carriersBus N');
  expect(lines[0]).toContain('5,0007003004,000');
  expect(lines[1]).toContain('Region north');
  expect(lines[1]).toContain('6,000 (2035)');
  expect(lines[2]).toContain('Begins in one yearwind');
  expect(lines[2]).toContain('----Remove');
  expect(lines[4]).toBe('bus X is not in buses');
  expect(root.textContent).toContain('a note');
});

it('changes and removes a row', async () => {
  const { edit, at } = await show();
  await setValue(at('Limit 1: MW'), '9000');
  await act(async () => { at('Limit 1: MW')?.dispatchEvent(new FocusEvent('focusout', { bubbles: true })); });
  expect(edit).toHaveBeenLastCalledWith(LIMITS, [{ op: 'set', row: 0, column: 'mw', value: 9000 }]);
  await click(at('Remove limit 3'));
  expect(edit).toHaveBeenLastCalledWith(LIMITS, [{ op: 'deleteRows', rows: [2] }]);
});

it('adds a total for a carrier at a bus once the place and the MW are stated', async () => {
  const { root, edit, calls, at } = await show();
  await setValue(at('Carrier'), 'wind');
  await setValue(at('Where'), 'bus');
  await setValue(at('New MW'), '500');
  expect(button(root, 'Add limit')?.disabled).toBe(true);
  await setValue(at('Bus'), 'S');
  await click(button(root, 'Add limit'));
  await settle();
  expect(calls.find((c) => c.url.endsWith('/plan'))?.body).toMatchObject({ choice: { kind: 'total', applies_to: 'wind', bus: 'S', mw: '500' } });
  expect(edit).toHaveBeenLastCalledWith(LIMITS, [{ op: 'addRow', values: { mw: 1 } }]);
});

it('says why the server refuses a row', async () => {
  const { root, edit, at } = await show(() => ({ status: 422, json: { detail: 'from_year is after to_year' } }));
  await setValue(at('New MW'), '5');
  await click(button(root, 'Add limit'));
  await settle();
  expect(root.textContent).toContain('from_year is after to_year');
  expect(edit).not.toHaveBeenCalled();
});

it('states the queue of a yearly limit', async () => {
  const { edit, at } = await show();
  const select = at('Limit 3: queue') as unknown as HTMLSelectElement;
  act(() => { select.value = 'next_that_fits'; select.dispatchEvent(new Event('change', { bubbles: true })); });
  expect(edit).toHaveBeenLastCalledWith(LIMITS, [{ op: 'set', row: 2, column: 'queue', value: 'next_that_fits' }]);
});
