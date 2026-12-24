/** Each part shows its own candidates, projects and limits, and edits the rows of the whole sheet at their place. */
import React, { act } from 'react';
import { afterEach, beforeEach, expect, it, jest } from '@jest/globals';
import { mount, setValue, settle, stubFetch, type Mounted } from 'app/testing/dom';
import type { WorkbookModel } from 'app/types';
import { NetworkExpansion } from 'network/expansion/sections/NetworkExpansion';
import { StorageExpansion } from 'storage/expansion/StorageExpansion';
import type { ExpansionRoom } from '../api';
import type { PartExpansionProps } from './PartExpansion';

const limit = (row: number, applies_to: string) => ({
  row, kind: 'building', applies_to, bus: null, region: null, mw: 5, from_year: null, to_year: null, source: null, wrong: null, remark: null,
  year: null, standing: null, building: null, waiting: null, left: null, tightest_year: null,
});
const limits = { sheet: 'RAGNAROK_SimBuildLimits', year: 2030, rows: [limit(1, 'solar'), limit(2, 'battery')], notes: [], carriers: ['battery', 'solar'], buses: ['N'], regions: [], region_hint: null };
const room = (part: 'storage' | 'network'): ExpansionRoom => ({
  year: 2030, parts: [], notes: ['a note'], lines: part === 'network' ? [{ part, line: 'ac', component: 'lines', stated: 100, most: 40, added: 10, left: 30 }] : [],
  candidates: [{ part, component: 'stores', name: 'tank', carrier: 'battery', bus: 'N', column: 'e_nom', unit: 'MWh', size: 4, least: 0, most: null, room: null, electricPerUnit: 1 }],
  projects: part === 'storage' ? [{ part, project: 'cells', carrier: 'battery', bus: 'N', most: 100, used: 20, left: 80, room: 50 }] : [],
  limits: part === 'storage' ? [{ row: 2 }] : [], growth: part === 'storage' ? [{ row: 1, carrier: 'battery' }] : [],
});

let mounted: Mounted | null = null;
beforeEach(() => localStorage.clear());
afterEach(async () => { await mounted?.unmount(); mounted = null; });

const show = async (Page: (p: PartExpansionProps) => React.ReactElement, part: 'storage' | 'network') => {
  const calls = stubFetch((url: string) => ({ json: url.endsWith('/api/expansion/room') ? room(part) : limits }));
  const onUpdateRow = jest.fn();
  const model = { carriers: [{ name: 'solar' }, { name: 'battery' }] } as unknown as WorkbookModel;
  const market = { model: model as unknown as Record<string, unknown>, onEdit: async () => undefined } as unknown as PartExpansionProps['market'];
  mounted = await mount(<Page model={model} market={market} pathwayConfig={{ enabled: true } as PartExpansionProps['pathwayConfig']} onUpdateRow={onUpdateRow} />);
  await settle();
  await settle();
  return { root: mounted.container, calls, onUpdateRow };
};

it('a part asks for itself and shows its own limits and carriers only', async () => {
  const { root, calls, onUpdateRow } = await show(StorageExpansion, 'storage');
  expect(calls[0].body).toMatchObject({ part: 'storage' });
  expect(root.querySelector('[aria-label="Candidates of storage"] tbody')?.textContent).toBe('tankstoresbatteryMWh40no limitno limit');
  expect(root.querySelector('[aria-label="Projects of storage"] tbody')?.textContent).toBe('cellsbatteryN100208050');
  expect(root.querySelector('[aria-label="Limit 2: MW"]')).not.toBeNull();
  expect(root.querySelector('[aria-label="Limit 1: MW"]')).toBeNull();
  expect(root.querySelector('[aria-label="solar max_growth"]')).toBeNull();
  const growth = root.querySelector('[aria-label="battery max_growth"]') as HTMLInputElement;
  await setValue(growth, '7');
  await act(async () => { growth.dispatchEvent(new FocusEvent('focusout', { bubbles: true })); });
  expect(onUpdateRow).toHaveBeenLastCalledWith('carriers', 1, 'max_growth', 7);
});

it('the network shows its lines and no limit of plants', async () => {
  const { root } = await show(NetworkExpansion, 'network');
  expect(root.querySelector('[aria-label="Lines of network"] tbody')?.textContent).toBe('aclines100104030');
  expect(root.textContent).not.toContain('Limits on new capacity');
  expect(root.textContent).toContain('a note');
});
