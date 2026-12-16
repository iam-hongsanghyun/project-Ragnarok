/**
 * ChainView: settings are kept as a project key and bounded; plans are written through the backend and read back.
 */
import React from 'react';
import { afterEach, beforeEach, describe, expect, it, jest } from '@jest/globals';
import * as api from 'lib/api/chain';
import { ChainView } from './ChainView';
import { button, click, mount, setValue, type Mounted } from '../../shared/testing/dom';

jest.mock('lib/api/chain', () => {
  // A mock factory may not use the imported `jest`.
  const { jest: j } = require('@jest/globals');
  return { ...j.requireActual('lib/api/chain'), getChainPaths: j.fn(), setChainPath: j.fn(), deleteChainPath: j.fn() };
});
const mocked = jest.mocked(api);

const plan: api.ChainPath = {
  kind: 'yearly_limits', name: 'co2', method: 'target', band: 0.25, ownMethod: null, ownBand: null, unit: 'tCO2', points: 2,
  firstTime: '2030-01-01', lastTime: '2030-12-31', lastValue: 900, minPrice: 20, maxPrice: 30,
};
const band: api.ChainSetting = {
  key: 'band', label: 'Price band of target', value: 0.25, startingValue: 0.25, isSet: false, unit: 'share of the price', meaning: 'm',
  effect: '5 to 9 % dearer', choices: [], min: 0, below: 1,
};
const method: api.ChainSetting = { ...band, key: 'method', label: 'Method', value: 'target', startingValue: 'target', effect: '', choices: ['target', 'hard', 'price'], min: null, below: null };
const info = (patch: Partial<api.ChainPathsInfo> = {}): api.ChainPathsInfo => ({
  paths: [plan], problem: null, settings: [method, band], methods: ['target', 'hard', 'price'],
  canFollow: { yearly_limits: [{ name: 'co2', unit: 'tCO2', source: 'global_constraints', total: 900 }], storage_level: [] }, rolling: true, ...patch,
});

let mounted: Mounted | null = null;
const calls: string[] = [];
const sync = async () => { calls.push('sync'); };
const refresh = async () => { calls.push('refresh'); };
const model = {};
const show = async () => {
  mounted = await mount(<ChainView model={model} hasModel onSessionSync={sync} onSessionRefresh={refresh} />);
  return mounted.container;
};
const field = (root: HTMLElement, label: string) => root.querySelector<HTMLInputElement>(`[aria-label="${label}"]`);
const enter = async (node: HTMLInputElement | null, value: string) => {
  await setValue(node, value);
  await React.act(async () => { node?.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true })); });
};
const stored = () => JSON.parse(window.localStorage.getItem(api.CHAIN_SETTINGS_KEY) ?? 'null');

beforeEach(() => {
  window.localStorage.clear();
  calls.length = 0;
  mocked.getChainPaths.mockResolvedValue(info());
  mocked.setChainPath.mockResolvedValue({ path: plan, warning: null });
  mocked.deleteChainPath.mockResolvedValue({ rowsLeft: 0 });
});
afterEach(async () => { await mounted?.unmount(); mounted = null; jest.resetAllMocks(); });

describe('settings', () => {
  it('shows the measured effect, stores a change in the project key and goes back to the starting value', async () => {
    const root = await show();
    expect(root.textContent).toContain('5 to 9 % dearer');
    await enter(field(root, 'Price band of target'), '0.5');
    expect(stored()).toEqual({ band: 0.5 });
    expect(field(root, 'Band of co2')?.placeholder).toBe('0.5 (setting)');
    await click(button(root, 'Back to 0.25'));
    expect(stored()).toEqual({});
  });

  it('does not store a value outside the bounds', async () => {
    const root = await show();
    await setValue(field(root, 'Price band of target'), '1');
    expect(root.textContent).toContain('Must be below 1.');
    await enter(field(root, 'Price band of target'), '1');
    expect(stored()).toEqual({});
    expect(field(root, 'Price band of target')?.value).toBe('0.25');
  });
});

describe('plans', () => {
  it('writes the method and band of one plan through the backend, syncing before and refreshing after', async () => {
    const root = await show();
    calls.length = 0;
    await enter(field(root, 'Band of co2'), '0.4');
    expect(mocked.setChainPath).toHaveBeenLastCalledWith({ kind: 'yearly_limits', name: 'co2', band: 0.4 });
    expect(calls).toEqual(['sync', 'refresh']);
    await setValue(root.querySelector<HTMLSelectElement>('[aria-label="Method of co2"]'), 'hard');
    expect(mocked.setChainPath).toHaveBeenLastCalledWith({ kind: 'yearly_limits', name: 'co2', method: 'hard' });
  });

  it('clears the own band of a plan when the field is emptied', async () => {
    mocked.getChainPaths.mockResolvedValue(info({ paths: [{ ...plan, band: 0.4, ownBand: 0.4 }] }));
    const root = await show();
    await enter(field(root, 'Band of co2'), '');
    expect(mocked.setChainPath).toHaveBeenLastCalledWith({ kind: 'yearly_limits', name: 'co2', band: 'default' });
  });

  it('adds a plan from pasted lines and keeps the editor open with the reason when a line is wrong', async () => {
    mocked.getChainPaths.mockResolvedValue(info({ paths: [] }));
    const root = await show();
    await click(button(root, 'Add plan'));
    await setValue(field(root, 'Name of the limit or storage'), 'co2');
    const area = root.querySelector<HTMLTextAreaElement>('textarea');
    const type = async (text: string) => {
      const set = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')?.set;
      await React.act(async () => { set?.call(area, text); area?.dispatchEvent(new Event('input', { bubbles: true })); });
    };
    await type('2030-01-01\tx\t5');
    await click(button(root, 'Save plan'));
    expect(root.textContent).toContain('Line 1: value "x" is not a number.');
    expect(mocked.setChainPath).not.toHaveBeenCalled();
    await type('2030-01-01\t0\t5\n2030-12-31\t900\t5');
    await click(button(root, 'Save plan'));
    expect(mocked.setChainPath).toHaveBeenCalledWith({
      kind: 'yearly_limits', name: 'co2', unit: 'tCO2', rows: [{ time: '2030-01-01', value: 0, price: 5 }, { time: '2030-12-31', value: 900, price: 5 }],
    });
  });

  it('deletes a plan, and shows a server error and a sheet that cannot be read', async () => {
    mocked.getChainPaths.mockResolvedValue(info({ problem: 'kind must be', rolling: false }));
    const root = await show();
    expect(root.textContent).toContain('a run would stop: kind must be');
    expect(root.textContent).toContain('Rolling horizon is off');
    mocked.deleteChainPath.mockRejectedValueOnce(new Error('no plan'));
    await click(button(root, 'Delete'));
    expect(mocked.deleteChainPath).toHaveBeenCalledWith('yearly_limits', 'co2');
    expect(root.textContent).toContain('no plan');
  });
});

describe('points as text', () => {
  it('round-trips, and reads commas, a header and blank lines', () => {
    const rows = [{ time: '2030-01-01 00:00', value: 0 }, { time: '2030-06-01 00:00', value: 10, price: 2 }];
    expect(api.textToPoints(api.pointsToText(rows))).toEqual(rows);
    expect(api.textToPoints('time,value,price\n\n2030-01-01, 1, 2\r\n')).toEqual([{ time: '2030-01-01', value: 1, price: 2 }]);
    expect(() => api.textToPoints('2030-01-01,1,2,3')).toThrow('Line 1');
  });
});
