/** EvFleetsSection: a new fleet has no values of its own, and the example data come only with the button. */
import React from 'react';
import { afterEach, beforeEach, expect, it, jest } from '@jest/globals';
import { loadEvFleetExample } from 'component/demand/ev/api';
import { button, click, mount, setValue, type Mounted } from 'app/testing/dom';
import type { WorkbookModel } from 'app/types';
import { EvFleetsSection, fillBlanks } from './EvFleets';

jest.mock('component/demand/ev/api');
const load = jest.mocked(loadEvFleetExample);

let mounted: Mounted | null = null;
beforeEach(() => { localStorage.clear(); });
afterEach(async () => { await mounted?.unmount(); mounted = null; jest.resetAllMocks(); });

it('starts blank and fills only the blank fields with the example data when asked', async () => {
  load.mockResolvedValue({ chargeEfficiency: 0.9, dischargeEfficiency: 0.8, cyclic: true, driving: [1, 0] });
  mounted = await mount(<EvFleetsSection model={{ buses: [{ name: 'north' }] } as unknown as WorkbookModel} />);
  const root = mounted.container;
  const field = (label: string) => root.querySelector<HTMLInputElement>(`[aria-label="${label}"]`);
  await click(button(root, 'Add fleet'));
  expect(load).not.toHaveBeenCalled();
  expect(field('Grid bus')?.value).toBe('');
  expect(field('Charge efficiency (0-1)')?.value).toBe('');
  expect(button(root, 'Cyclic')?.className).toContain('tb-btn--muted');
  await setValue(field('Charge efficiency (0-1)'), '0.95');
  await click(button(root, 'Load example fleet data'));
  expect(field('Charge efficiency (0-1)')?.value).toBe('0.95');
  expect(field('Discharge efficiency (0-1)')?.value).toBe('0.8');
  expect(field('driving')?.value).toBe('1, 0');
  expect(button(root, 'Cyclic')?.className).not.toContain('tb-btn--muted');
});

it('keeps a stated 0 and a stated no', () => {
  expect(fillBlanks({ name: 'a', bus: '', v2gShare: 0, cyclic: false }, { v2gShare: 1, cyclic: true, initialSoc: 0.5 }))
    .toEqual({ name: 'a', bus: '', v2gShare: 0, cyclic: false, initialSoc: 0.5 });
});
