/** EvFleetsSection: a new fleet has no values of its own. */
import React from 'react';
import { afterEach, beforeEach, expect, it, jest } from '@jest/globals';
import { button, click, mount, setValue, type Mounted } from 'app/testing/dom';
import type { WorkbookModel } from 'app/types';
import { EvFleetsSection } from './EvFleets';

jest.mock('component/demand/ev/api');

let mounted: Mounted | null = null;
beforeEach(() => { localStorage.clear(); });
afterEach(async () => { await mounted?.unmount(); mounted = null; });

it('starts blank and keeps what is entered', async () => {
  mounted = await mount(<EvFleetsSection model={{ buses: [{ name: 'north' }] } as unknown as WorkbookModel} />);
  const root = mounted.container;
  const field = (label: string) => root.querySelector<HTMLInputElement>(`[aria-label="${label}"]`);
  await click(button(root, 'Add fleet'));
  expect(field('Grid bus')?.value).toBe('');
  expect(field('Vehicles')?.value).toBe('');
  expect(field('Charge efficiency (0-1)')?.value).toBe('');
  expect(field('driving')?.value).toBe('');
  expect(button(root, 'Cyclic')?.className).toContain('tb-btn--muted');
  await setValue(field('Charge efficiency (0-1)'), '0.95');
  expect(field('Charge efficiency (0-1)')?.value).toBe('0.95');
});
