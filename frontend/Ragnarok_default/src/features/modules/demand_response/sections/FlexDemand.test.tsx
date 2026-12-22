/**
 * FlexDemand: the resource list, saving through the server with the browser's edits sent first, and the reasons it shows.
 */
import React from 'react';
import { afterEach, beforeEach, describe, expect, it, jest } from '@jest/globals';
import { listFlexDemand, previewFlexDemand, removeFlexDemand, setFlexDemand, type FlexDemandList } from 'features/modules/demand_response/api';
import { button, click, mount, setValue, settle, type Mounted } from 'shared/testing/dom';
import { FlexDemand, hourlyValues } from './FlexDemand';

jest.mock('features/modules/demand_response/api');
let foreignChange: () => void = () => undefined;
jest.mock('features/core/session/useSessionSync', () => ({ useSessionSync: (handler: () => void) => { foreignChange = handler; } }));
const list = jest.mocked(listFlexDemand);
const save = jest.mocked(setFlexDemand);
const remove = jest.mocked(removeFlexDemand);
const preview = jest.mocked(previewFlexDemand);

const cut = { name: 'lifts', kind: 'reduce' as const, load: 'office', p_max_mw: 3, cost: 50, hourlyMin: false, hourlyMax: true };
const stored = (more: Partial<FlexDemandList> = {}): FlexDemandList => ({ sheet: 'RAGNAROK_FlexDemand', resources: [cut], problem: null, loads: ['office'], buses: ['north'], ...more });

let mounted: Mounted | null = null;
const order: string[] = [];
const sync = async () => { order.push('sync'); };
const reload = async () => { order.push('reload'); };
beforeEach(() => { order.length = 0; list.mockResolvedValue(stored()); });
afterEach(async () => { await mounted?.unmount(); mounted = null; jest.resetAllMocks(); });

const show = async (): Promise<HTMLElement> => {
  mounted = await mount(<FlexDemand onSessionSync={sync} onSessionReload={reload} />);
  await settle();
  return mounted.container;
};
const field = (root: HTMLElement, label: string) => root.querySelector<HTMLInputElement>(`[aria-label="${label}"]`);

describe('FlexDemand', () => {
  it('adds work with a deadline: the row has only what the kind uses, and the browser model goes first and comes back', async () => {
    save.mockImplementation(async () => { order.push('set'); return stored(); });
    const root = await show();
    await click(button(root, 'Add resource'));
    await setValue(field(root, 'Name'), 'training');
    await setValue(root.querySelector('select[aria-label="Kind"]'), 'serve');
    await setValue(root.querySelector('select[aria-label="Load or bus"]'), 'north');
    await setValue(field(root, 'Upper power limit (MW)'), '20');
    await setValue(field(root, 'Energy (MWh)'), '50');
    await setValue(field(root, 'Last snapshot'), '2030-01-01 03:00');
    await click(button(root, 'Save resource'));
    await settle();
    expect(save).toHaveBeenCalledWith({ name: 'training', kind: 'serve', bus: 'north', p_max_mw: 20, energy_mwh: 50, end: '2030-01-01 03:00' }, null, null);
    expect(order).toEqual(['sync', 'set', 'reload']);
  });

  it('changes a resource and keeps its hourly values, and a shift takes a period, a window and a cost', async () => {
    save.mockResolvedValue(stored());
    const root = await show();
    expect(root.textContent).toContain('0 to hourly');
    await click(button(root, 'Change'));
    expect(field(root, 'Name')?.disabled).toBe(true);
    await setValue(field(root, 'Cost (per MWh)'), '60');
    await click(button(root, 'Save resource'));
    await settle();
    expect(save).toHaveBeenCalledWith({ name: 'lifts', kind: 'reduce', load: 'office', p_max_mw: 3, cost: 60 }, null, null);
    await click(button(root, 'Change'));
    await setValue(root.querySelector('select[aria-label="Kind"]'), 'shift');
    await setValue(field(root, 'Energy (MWh)'), '4');
    await setValue(field(root, 'Energy counts per'), 'day');
    await setValue(field(root, 'First snapshot'), '2030-01-01 06:00');
    await click(button(root, 'Save resource'));
    await settle();
    expect(save).toHaveBeenLastCalledWith(
      { name: 'lifts', kind: 'shift', load: 'office', p_max_mw: 3, cost: 50, energy_mwh: 4, per: 'day', start: '2030-01-01 06:00' }, null, null);
  });

  it('adds a site of a serve resource: its bus and factor are stored, and energy and period are not offered', async () => {
    const training = { name: 'training', kind: 'serve' as const, bus: 'north', p_max_mw: 20, energy_mwh: 50, hourlyMin: false, hourlyMax: false };
    list.mockResolvedValue(stored({ resources: [training], buses: ['north', 'south'] }));
    save.mockResolvedValue(stored());
    const root = await show();
    await click(button(root, 'Add resource'));
    await setValue(field(root, 'Name'), 'hall');
    await setValue(root.querySelector('select[aria-label="Kind"]'), 'site');
    await setValue(root.querySelector('select[aria-label="Load or bus"]'), 'training');
    expect((button(root, 'Save resource') as HTMLButtonElement).disabled).toBe(true);
    await setValue(root.querySelector('select[aria-label="Bus of the site"]'), 'south');
    await setValue(field(root, 'Upper power limit (MW)'), '12');
    await setValue(field(root, 'Drawn per MWh served'), '1.2');
    expect(field(root, 'Energy (MWh)')).toBeNull();
    expect(field(root, 'Energy counts per')).toBeNull();
    await click(button(root, 'Save resource'));
    await settle();
    expect(save).toHaveBeenCalledWith({ name: 'hall', kind: 'site', load: 'training', bus: 'south', p_max_mw: 12, factor: 1.2 }, null, null);
  });

  it('stores limits on the calls of a reduction, and drops them for another kind', async () => {
    save.mockResolvedValue(stored());
    const root = await show();
    await click(button(root, 'Change'));
    await setValue(field(root, 'Most calls'), '5');
    await setValue(field(root, 'Longest call (h)'), '4');
    await setValue(field(root, 'Rest between calls (h)'), '20');
    await setValue(field(root, 'Levels'), '10%, 20%');
    await click(button(root, 'Save resource'));
    await settle();
    expect(save).toHaveBeenCalledWith(
      { name: 'lifts', kind: 'reduce', load: 'office', p_max_mw: 3, cost: 50, max_calls: 5, max_call_h: 4, rest_h: 20, levels: '10%, 20%' }, null, null);
    await click(button(root, 'Change'));
    await setValue(field(root, 'Most calls'), '5');
    await setValue(root.querySelector('select[aria-label="Kind"]'), 'shift');
    expect(field(root, 'Most calls')).toBeNull();
    expect(field(root, 'Levels')).toBeNull();
    await click(button(root, 'Save resource'));
    await settle();
    expect(save).toHaveBeenLastCalledWith({ name: 'lifts', kind: 'shift', load: 'office', p_max_mw: 3, cost: 50 }, null, null);
  });

  it('shows why a run would stop and why the server refused, and keeps the form open', async () => {
    list.mockResolvedValue(stored({ problem: "the load 'gone' is not in the model." }));
    save.mockRejectedValue(new Error('cost is needed'));
    const root = await show();
    expect(root.textContent).toContain("A run would stop: the load 'gone' is not in the model.");
    await click(button(root, 'Change'));
    await click(button(root, 'Save resource'));
    await settle();
    expect(root.textContent).toContain('cost is needed');
    expect(button(root, 'Save resource')).not.toBeNull();
  });

  it('removes and previews', async () => {
    remove.mockResolvedValue(stored({ resources: [] }));
    preview.mockResolvedValue({ components: { links: [{ name: 'drlink_office', p_nom: 9 }] }, notes: ['Flexible demand: lifts.'] });
    const root = await show();
    await click(button(root, 'Preview resources'));
    await settle();
    expect(root.textContent).toContain('drlink_office');
    await click(button(root, 'Remove'));
    expect(remove).toHaveBeenCalledWith('lifts');
  });

  it('reads the list again when an agent changed the project', async () => {
    const root = await show();
    list.mockResolvedValue(stored({ resources: [cut, { ...cut, name: 'pumps' }] }));
    foreignChange();
    await settle();
    expect(root.textContent).toContain('pumps');
  });

  it('reads hourly values: blank keeps, the box removes, text is refused', () => {
    expect(hourlyValues({ text: ' ', remove: false }, 'x')).toBeNull();
    expect(hourlyValues({ text: '1', remove: true }, 'x')).toEqual([]);
    expect(hourlyValues({ text: '1, 2.5\n3', remove: false }, 'x')).toEqual([1, 2.5, 3]);
    expect(() => hourlyValues({ text: '1 a', remove: false }, 'Upper')).toThrow('Upper: a is not a number.');
  });
});
