/**
 * ChainView: settings are kept as a project key and bounded; plans are written through the backend and read back.
 */
import React from 'react';
import { afterEach, beforeEach, describe, expect, it, jest } from '@jest/globals';
import * as outages from 'app/outages/api';
import * as api from 'market/structure/stages/chain/api';
import { APP_STATE_LIVE_EVENT } from 'app/project_settings/logic/appState';
import { ChainView } from './ChainView';
import { NetworkResult } from './PasaRegions';
import { WaterResult } from './WaterValues';
import type { QueueJob } from 'app/types';
import { button, click, mount, setValue, type Mounted } from 'app/testing/dom';

jest.mock('app/outages/api', () => {
  const { jest: j } = require('@jest/globals');
  return { getMaintenance: j.fn(), planMaintenance: j.fn(), placeMaintenance: j.fn(), setMaintenance: j.fn(), getPartialOutages: j.fn(), setPartialOutages: j.fn() };
});
jest.mock('market/structure/stages/chain/api', () => {
  // A mock factory may not use the imported `jest`.
  const { jest: j } = require('@jest/globals');
  return { ...j.requireActual('market/structure/stages/chain/api'), getChainPaths: j.fn(), setChainPath: j.fn(), deleteChainPath: j.fn(),
    buildChainPaths: j.fn(), previewChain: j.fn(), runChain: j.fn(), getChainRuns: j.fn(), compareChainRun: j.fn(), rerunChainSt: j.fn(), getMadePlan: j.fn(), applyMadePlan: j.fn(),
    getChainTables: j.fn(), checkChain: j.fn(), chainOfTemplate: j.fn(), getInflowScenarios: j.fn(), setInflowScenarios: j.fn(), getWaterValues: j.fn(), getWaterPoints: j.fn(), getPasaRegions: j.fn(), applyCapacities: j.fn() };
});
const mocked = jest.mocked(api);
const mockedOutages = jest.mocked(outages);
jest.mock('app/charts/echarts/useEChart', () => ({ useEChart: () => ({ current: null }) }));

const plan: api.ChainPath = {
  kind: 'yearly_limits', name: 'co2', method: 'target', band: 0.25, ownMethod: null, ownBand: null, unit: 'tCO2', points: 2,
  firstTime: '2030-01-01', lastTime: '2030-12-31', lastValue: 900, minPrice: 20, maxPrice: 30,
};
const band: api.ChainSetting = {
  key: 'band', label: 'Price band of target', value: 0.25, startingValue: 0.25, isSet: false, unit: 'share of the price', meaning: 'm',
  effect: '5 to 9 % dearer', choices: [], min: 0, below: 1, group: 'follow',
};
const step: api.ChainSetting = { ...band, key: 'stepHours', label: 'Time step of the MT run', value: 3, startingValue: 3, unit: 'h', effect: '', min: 0.25, below: null, group: 'mt' };
const made: api.MadePlan = { run: 'mt-1', paths: [{ ...plan, minPrice: 20.00000001, maxPrice: 20 }], leftOut: ['bat: holds 4 h'], stepHours: 6, commitment: 'off', runStart: '2030-01-01T00:00:00', runEnd: '2031-01-01T00:00:00' };
const method: api.ChainSetting = { ...band, key: 'method', label: 'Method', value: 'target', startingValue: 'target', effect: '', choices: ['target', 'hard', 'price'], min: null, below: null };
const info = (patch: Partial<api.ChainPathsInfo> = {}): api.ChainPathsInfo => ({
  paths: [plan], problem: null, settings: [method, band, step], methods: ['target', 'hard', 'price'],
  canFollow: { yearly_limits: [{ name: 'co2', unit: 'tCO2', source: 'global_constraints', total: 900 }], storage_level: [] }, rolling: true, ...patch,
});

const own = (s: api.ChainSetting, patch: Partial<api.StageSetting> = {}): api.StageSetting => ({ ...s, onlyWith: null, ...patch });
const choice = (key: string, label: string, startingValue: string | null, choices: string[]) => own({ ...method, key, label, choices }, { startingValue, unit: '' });
const hours = (key: string, label: string, onlyWith: [string, string]) => own({ ...band, key, label, effect: '', min: 0, below: null }, { startingValue: null, onlyWith });
const tables: api.ChainTables = {
  kinds: [
    { kind: 'invest', label: 'LT', meaning: 'chooses capacities', settings: [own({ ...step, key: 'ltStepHours', label: 'Time step of the LT run' })] },
    { kind: 'adequacy', label: 'PASA', meaning: 'dates', settings: [] },
    { kind: 'dispatch', label: 'MT', meaning: 'plans', settings: [own({ ...step, label: 'Time step' })] },
    { kind: 'rolling', label: 'ST', meaning: 'windows', settings: [
      choice('window', 'Windows', null, ['hours', 'month']), hours('windowHours', 'Window length', ['window', 'hours']), hours('lookaheadDays', 'Look-ahead of a month', ['window', 'month']),
      choice('outages', 'Outages', 'off', ['off', 'average', 'samples']), own({ ...band, key: 'outageSamples', label: 'Samples', min: 1, below: null }, { startingValue: 10, onlyWith: ['outages', 'samples'] }),
    ] },
  ],
  links: [
    { quantity: 'capacities', label: 'Capacities', from: 'invest', to: ['adequacy', 'dispatch', 'rolling'], methods: ['fixed'], automatic: true },
    { quantity: 'maintenance', label: 'Maintenance dates', from: 'adequacy', to: ['dispatch', 'rolling'], methods: ['fixed'], automatic: true },
    { quantity: 'yearly_limits', label: 'Yearly limit', from: 'dispatch', to: ['rolling'], methods: ['target', 'hard', 'price'], automatic: false },
    { quantity: 'storage_level', label: 'Storage level', from: 'dispatch', to: ['rolling'], methods: ['target', 'hard', 'price'], automatic: false },
  ],
  templates: [
    { id: 'lt-pasa-mt-st/project', name: 'LT, PASA, MT, ST: project settings', stages: 'LT, PASA, MT, ST', level: 'project settings', meaning: 'all from the project' },
    { id: 'mt-st/fast', name: 'MT, ST: fast', stages: 'MT, ST', level: 'fast', meaning: 'coarse' },
  ],
};

const sheets = (patch: Partial<outages.MaintenanceInfo> = {}): outages.MaintenanceInfo => ({
  schedule: [], rules: [], waiting: [], ruleKinds: ['group', 'crew', 'gap', 'allowed', 'excluded'], components: ['generators', 'links', 'processes'], ...patch,
});

const inflow = (patch: Partial<api.InflowScenarios> = {}): api.InflowScenarios => ({
  rows: [], sources: ['model', 'year', 'series'], used: [], problem: null, inflow: [], years: [2030], assets: [], columns: [], leftover: [], series: 'RAGNAROK_InflowSeries', ...patch,
});

let mounted: Mounted | null = null;
const calls: string[] = [];
const sync = async () => { calls.push('sync'); };
const refresh = async () => { calls.push('refresh'); };
const model = {};
const body = { scenario: { carbonPrice: 5 }, options: { snapshotStart: 0 } };
const view = (jobs: QueueJob[] = []) => (
  <ChainView model={model} hasModel onSessionSync={sync} onSessionRefresh={refresh} buildRunBody={() => body} jobs={jobs} onQueued={() => { calls.push('queued'); }} />
);
const show = async () => {
  mounted = await mount(view());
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
  mocked.getChainPaths.mockImplementation(async () => info());
  mocked.setChainPath.mockResolvedValue({ path: plan, warning: null });
  mocked.deleteChainPath.mockResolvedValue({ rowsLeft: 0 });
  mocked.getMadePlan.mockResolvedValue({ run: null, paths: [], leftOut: [] });
  mocked.buildChainPaths.mockResolvedValue({ id: 'j1', position: 1 });
  mocked.applyMadePlan.mockResolvedValue({ paths: [], warning: null });
  mocked.getChainRuns.mockResolvedValue({ runs: [] });
  mockedOutages.getMaintenance.mockResolvedValue(sheets());
  mockedOutages.getPartialOutages.mockResolvedValue({ rows: [], problem: null });
  mocked.getInflowScenarios.mockResolvedValue(inflow());
  mocked.getChainTables.mockResolvedValue(tables);
  mocked.checkChain.mockImplementation(async (definition) => ({ definition, template: null, problems: [] }));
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

  it('names the investment period of a plan when it writes it', async () => {
    mocked.getChainPaths.mockResolvedValue(info({ paths: [plan, { ...plan, period: 2040 }] }));
    const root = await show();
    expect(root.textContent).toContain('period 2040');
    await enter(field(root, 'Band of co2 2040'), '0.4');
    expect(mocked.setChainPath).toHaveBeenLastCalledWith({ kind: 'yearly_limits', name: 'co2', period: 2040, band: 0.4 });
  });

  it('deletes a plan, and shows a server error and a sheet that cannot be read', async () => {
    mocked.getChainPaths.mockResolvedValue(info({ problem: 'kind must be', rolling: false }));
    const root = await show();
    expect(root.textContent).toContain('a run would stop: kind must be');
    expect(root.textContent).toContain('Rolling horizon is off');
    mocked.deleteChainPath.mockRejectedValueOnce(new Error('no plan'));
    await click(button(root, 'Delete'));
    expect(mocked.deleteChainPath).toHaveBeenCalledWith({ kind: 'yearly_limits', name: 'co2' });
    expect(root.textContent).toContain('no plan');
  });
});

describe('an MT run', () => {
  const job = (status: QueueJob['status'], error?: string): QueueJob => ({ id: 'j1', label: 'MT plan', status, submittedAt: '', error });

  it('is queued with the run settings and its own, and its plans are read when it is done, then applied', async () => {
    const root = await show();
    await enter(field(root, 'Time step of the MT run'), '6');
    calls.length = 0;
    await click(button(root, 'Make plans'));
    expect(mocked.buildChainPaths).toHaveBeenCalledWith(body, { stepHours: 6 });
    expect(calls).toEqual(['sync', 'queued']);
    expect(button(root, 'Make plans')?.disabled).toBe(true);
    await mounted?.rerender(view([job('running')]));
    expect(root.textContent).toContain('The MT run is running.');

    mocked.getMadePlan.mockResolvedValue(made);
    await mounted?.rerender(view([job('done')]));
    expect(root.textContent).toContain('Result of mt-1');
    expect(root.textContent).toContain('1 without a plan');
    expect(button(root, 'Make plans')?.disabled).toBe(false);
    expect(mocked.applyMadePlan).not.toHaveBeenCalled();
    calls.length = 0;
    await click(button(root, 'Apply all'));
    expect(mocked.applyMadePlan).toHaveBeenLastCalledWith('mt-1', undefined);
    expect(calls).toEqual(['sync', 'refresh']);
    await click(root.querySelector('[aria-label="Apply co2"]'));
    expect(mocked.applyMadePlan).toHaveBeenLastCalledWith('mt-1', ['co2']);
  });

  it('shows why it was refused or failed', async () => {
    mocked.buildChainPaths.mockRejectedValueOnce(new Error('capacities must be fixed'));
    const root = await show();
    await click(button(root, 'Make plans'));
    expect(root.textContent).toContain('capacities must be fixed');
    expect(button(root, 'Make plans')?.disabled).toBe(false);
    await click(button(root, 'Make plans'));
    await mounted?.rerender(view([job('error', 'infeasible')]));
    expect(root.textContent).toContain('The MT run failed: infeasible');
  });
});

describe('MT and ST in one run', () => {
  const job = (status: QueueJob['status'], patch: Partial<QueueJob> = {}): QueueJob => ({ id: 'c1', label: 'Run', status, submittedAt: '', ...patch });
  const definition = () => JSON.parse(window.localStorage.getItem(api.CHAIN_DEFINITION_KEY) ?? 'null') as api.ChainDefinition;
  const select = (root: HTMLElement, label: string) => root.querySelector<HTMLSelectElement>(`[aria-label="${label}"]`);

  it('keeps what passes and the ST windows in the project and runs with them', async () => {
    mocked.runChain.mockResolvedValue({ id: 'c1', position: 1 });
    const root = await show();
    expect(definition()).toEqual(api.STANDARD_CHAIN);
    await click(field(root, 'Pass: Storage level, mt to st'));
    await enter(field(root, 'Chain band: Yearly limit, mt to st'), '0.4');
    await setValue(select(root, 'st: Windows'), 'month');
    await enter(field(root, 'st: Look-ahead of a month'), '3');
    expect(api.planLinks(definition())).toEqual([{ from: 'mt', to: 'st', quantity: 'yearly_limits', band: 0.4 }]);
    expect(definition().stages[3].settings).toEqual({ window: 'month', lookaheadDays: 3 });
    calls.length = 0;
    await click(button(root, 'Run chain'));
    expect(mocked.runChain).toHaveBeenCalledWith(body, definition(), {});
    expect(calls).toEqual(['sync', 'queued']);
    await mounted?.rerender(view([job('running', { progress: { phase: 'solving', part: 'ST', solveIndex: 2, solveCount: 12 } })]));
    expect(root.textContent).toContain('ST: Solving window 2 of 12.');
    expect(button(root, 'Run chain')?.disabled).toBe(true);
    await mounted?.rerender(view([job('done', { runName: 'r-7' })]));
    expect(root.textContent).toContain('The result is r-7;');
    // The other window kind starts clean, and an own method drops the band.
    await setValue(select(root, 'st: Windows'), 'hours');
    expect(definition().stages[3].settings).toEqual({ window: 'hours' });
    await setValue(select(root, 'Chain method: Yearly limit, mt to st'), 'hard');
    expect(api.planLinks(definition())).toEqual([{ from: 'mt', to: 'st', quantity: 'yearly_limits', method: 'hard' }]);
    mocked.checkChain.mockImplementation(async (d) => ({ definition: d, template: null, problems: [{ stage: null, link: null, message: 'nothing passes' }] }));
    await click(field(root, 'Pass: Yearly limit, mt to st'));
    expect(button(root, 'Run chain')?.disabled).toBe(true);
    expect(root.textContent).toContain('nothing passes');
  });

  it('checks without running, and says which stage stopped', async () => {
    mocked.previewChain.mockResolvedValueOnce({ canRun: false, problem: 'capacities must be fixed', canPlan: { yearly_limits: 1, storage_level: 0 } });
    mocked.runChain.mockResolvedValue({ id: 'c1', position: 1 });
    const root = await show();
    await click(button(root, 'Check'));
    expect(root.textContent).toContain('It cannot run: capacities must be fixed');
    expect(mocked.runChain).not.toHaveBeenCalled();
    await click(button(root, 'Run chain'));
    await mounted?.rerender(view([job('error', { error: 'ST: infeasible' })]));
    expect(root.textContent).toContain('The run failed. ST: infeasible');
  });
});

describe('composing a chain', () => {
  const definition = () => JSON.parse(window.localStorage.getItem(api.CHAIN_DEFINITION_KEY) ?? 'null') as api.ChainDefinition;
  const card = (root: HTMLElement, id: string) => root.querySelector<HTMLElement>(`[aria-label="Stage ${id}"]`);
  const order = () => definition().stages.map((s) => s.id);

  it('removes, adds and moves stages, with the links that follow', async () => {
    const root = await show();
    await click(field(root, 'Remove mt'));
    expect([order(), api.planLinks(definition())]).toEqual([['lt', 'pasa', 'st'], []]);
    await setValue(root.querySelector<HTMLSelectElement>('[aria-label="Add a stage"]'), 'dispatch');
    expect(definition().stages).toEqual([{ id: 'lt', kind: 'invest' }, { id: 'pasa', kind: 'adequacy' }, { id: 'mt', kind: 'dispatch' }, { id: 'st', kind: 'rolling', settings: {} }]);
    expect(definition().links).toEqual(api.STANDARD_CHAIN.links);
    await click(field(root, 'Run lt later'));
    expect(order()).toEqual(['pasa', 'lt', 'mt', 'st']);
    expect(definition().links.filter((l) => l.quantity === 'capacities').map((l) => l.to)).toEqual(['mt', 'st']);
    await click(field(root, 'Run lt earlier'));
    expect(definition()).toEqual(api.STANDARD_CHAIN);
    await setValue(root.querySelector<HTMLSelectElement>('[aria-label="Kind of pasa"]'), 'dispatch');
    expect(order()).toEqual(['lt', 'mt2', 'mt', 'st']);
    expect(api.planLinks(definition()).map((l) => l.from)).toEqual(['mt', 'mt', 'mt2', 'mt2']);
  });

  it('shows each problem at its card or link, and does not run', async () => {
    mocked.checkChain.mockImplementation(async (d) => ({ definition: d, template: null, problems: [
      { stage: 'mt', link: null, message: 'stage mt: too early' }, { stage: null, link: { from: 'mt', to: 'st', quantity: 'storage_level' }, message: 'link storage_level: band' },
    ] }));
    const root = await show();
    expect([card(root, 'mt')?.textContent?.includes('too early'), card(root, 'st')?.textContent?.includes('too early')]).toEqual([true, false]);
    expect(field(root, 'Pass: Storage level, mt to st')?.closest('tr')?.textContent).toContain('link storage_level: band');
    expect(Array.from(root.querySelectorAll('.chain-error')).length).toBe(2);
    expect(button(root, 'Run chain')?.disabled).toBe(true);
  });

  it('takes a template as it is, names it, and lets it be changed', async () => {
    const fast: api.ChainDefinition = { version: 1, stages: [{ id: 'mt', kind: 'dispatch', settings: { stepHours: 6 } }, { id: 'st', kind: 'rolling', settings: { outages: 'average' } }], links: [{ from: 'mt', to: 'st', quantity: 'yearly_limits' }] };
    mocked.chainOfTemplate.mockResolvedValue({ definition: fast, template: 'mt-st/fast', problems: [] });
    mocked.checkChain.mockImplementation(async (d) => ({ definition: d, template: JSON.stringify(d) === JSON.stringify(fast) ? 'mt-st/fast' : null, problems: [] }));
    const root = await show();
    const pick = () => root.querySelector<HTMLSelectElement>('[aria-label="Template"]');
    expect(pick()?.value).toBe('');
    await setValue(pick(), 'mt-st/fast');
    expect(mocked.chainOfTemplate).toHaveBeenCalledWith('mt-st/fast');
    expect([definition(), pick()?.value]).toEqual([fast, 'mt-st/fast']);
    expect(card(root, 'mt')?.textContent).toContain('Time step: 6 h');
    await enter(field(root, 'mt: Time step'), '');
    expect(definition().stages[0].settings).toEqual({});
    expect([field(root, 'mt: Time step')?.placeholder, pick()?.value]).toEqual(['3 (setting)', '']);
  });

  it('lets the switch of the outages change the card that states them', async () => {
    const outages = { ...method, key: 'outages', label: 'Forced', startingValue: 'off', choices: ['off', 'average', 'samples'], group: 'outages' as const };
    mocked.getChainPaths.mockResolvedValue(info({ settings: [method, band, step, outages] }));
    window.localStorage.setItem(api.CHAIN_SETTINGS_KEY, JSON.stringify({ outages: 'average' }));
    window.localStorage.setItem(api.CHAIN_DEFINITION_KEY, JSON.stringify({
      ...api.STANDARD_CHAIN, stages: api.STANDARD_CHAIN.stages.map((s) => (s.id === 'st' ? { ...s, settings: { outages: 'samples', outageSamples: 2 } } : s)),
    }));
    const root = await show();
    const pick = root.querySelector<HTMLSelectElement>('[aria-label="Forced outages"]');
    expect(pick?.value).toBe('samples');
    await setValue(pick, 'off');
    expect([definition().stages[3].settings, stored(), pick?.value]).toEqual([{ outages: 'off' }, { outages: 'average' }, 'off']);
  });

  it('takes in a chain that an agent stored while the tab is open', async () => {
    const root = await show();
    await React.act(async () => {
      window.localStorage.setItem(api.CHAIN_DEFINITION_KEY, JSON.stringify({ ...api.STANDARD_CHAIN, stages: api.STANDARD_CHAIN.stages.slice(2), links: api.planLinks(api.STANDARD_CHAIN) }));
      window.dispatchEvent(new CustomEvent(APP_STATE_LIVE_EVENT, { detail: [api.CHAIN_DEFINITION_KEY] }));
    });
    expect([card(root, 'lt'), !!card(root, 'mt')]).toEqual([null, true]);
  });
});

describe('forced outages', () => {
  const setting = (key: string, startingValue: number, label: string): api.ChainSetting => ({ ...band, key, label, value: startingValue, startingValue, effect: '', min: 1, below: null, group: 'outages', whole: true });
  const outages = [{ ...method, key: 'outages', label: 'Forced outages in Run chain', startingValue: 'off', choices: ['off', 'average', 'samples'], group: 'outages' as const },
    setting('outageSamples', 10, 'Number of outage samples'), setting('defaultOutageRate', 1, 'Default rate')];
  const choose = (root: HTMLElement, value: string) => setValue(root.querySelector<HTMLSelectElement>('[aria-label="Forced outages"]'), value);

  it('is a switch that shows its settings, keeps them in the project and runs with them', async () => {
    mocked.getChainPaths.mockResolvedValue(info({ settings: [method, band, step, ...outages] }));
    mocked.runChain.mockResolvedValue({ id: 'c1', position: 1 });
    const root = await show();
    expect(field(root, 'Number of outage samples')).toBeNull();
    await choose(root, 'average');
    expect([field(root, 'Number of outage samples'), !!field(root, 'Default rate')]).toEqual([null, true]);
    await choose(root, 'samples');
    await setValue(field(root, 'Number of outage samples'), '2.5');
    expect(root.textContent).toContain('Enter a whole number.');
    await enter(field(root, 'Number of outage samples'), '4');
    expect(root.textContent).toContain('4 ST run(s), one after the other');
    await click(button(root, 'Run chain'));
    expect(mocked.runChain).toHaveBeenLastCalledWith(body, api.STANDARD_CHAIN, { outages: 'samples', outageSamples: 4 });
    await choose(root, 'off');
    expect(stored()).toEqual({ outageSamples: 4 });
  });

  it('offers the choice of samples, with the number PASA ranks only when it ranks', async () => {
    const pick = { ...method, key: 'outagePick', label: 'Which samples', startingValue: 'first', choices: ['first', 'middle', 'groups'], group: 'outages' as const };
    mocked.getChainPaths.mockResolvedValue(info({ settings: [method, band, step, ...outages, pick, { ...setting('loleSamples', 200, 'Samples of PASA'), group: 'loop' }] }));
    const root = await show();
    await choose(root, 'samples');
    expect(field(root, 'Samples of PASA')).toBeNull();
    await setValue(root.querySelector<HTMLSelectElement>('[aria-label="Which samples"]'), 'groups');
    expect(root.querySelectorAll('[aria-label="Samples of PASA"]').length).toBe(1);
    expect(root.textContent).toContain('chosen from the 200 samples that PASA ranks');
    expect(stored()).toEqual({ outages: 'samples', outagePick: 'groups' });
  });
});

describe('from one investment period to the next', () => {
  it('shows the settings of the hand-over and stores the choice', async () => {
    const carry = { ...method, key: 'carryLimits', label: 'Pass unused limits', startingValue: 'off', choices: ['off', 'on'], group: 'periods' as const };
    mocked.getChainPaths.mockResolvedValue(info({ settings: [method, band, step, carry] }));
    const root = await show();
    expect(root.textContent).toContain('What an investment period hands to the next');
    await setValue(root.querySelector<HTMLSelectElement>('[aria-label="Pass unused limits"]'), 'on');
    expect(stored()).toEqual({ carryLimits: 'on' });
  });
});

describe('a reliability target', () => {
  const number = (key: string, startingValue: number, label: string, group: 'loop' | 'outages' = 'loop'): api.ChainSetting => ({ ...band, key, label, value: startingValue, startingValue, effect: '', min: 0, below: null, group });
  const specs = [{ ...method, key: 'outages', label: 'Forced outages in Run chain', startingValue: 'off', choices: ['off', 'average', 'samples'], group: 'outages' as const },
    number('defaultOutageRate', 0.05, 'Default rate', 'outages'),
    { ...method, key: 'adequacyLoop', label: 'Build to a target', startingValue: 'off', choices: ['off', 'on'], group: 'loop' as const }, number('loleTarget', 3, 'Target')];

  it('is a switch that shows its settings and the outage rates once, and runs with them', async () => {
    mocked.getChainPaths.mockResolvedValue(info({ settings: [method, band, step, ...specs] }));
    mocked.runChain.mockResolvedValue({ id: 'c1', position: 1 });
    const root = await show();
    const box = () => field(root, 'Build to a reliability target');
    expect([box()?.checked, field(root, 'Target')]).toEqual([false, null]);
    await click(box());
    expect([!!field(root, 'Target'), !!field(root, 'Default rate')]).toEqual([true, true]);
    await setValue(root.querySelector<HTMLSelectElement>('[aria-label="Forced outages"]'), 'average');
    expect(root.querySelectorAll('[aria-label="Default rate"]').length).toBe(1);
    await enter(field(root, 'Target'), '8');
    await click(button(root, 'Run chain'));
    expect(mocked.runChain).toHaveBeenLastCalledWith(body, api.STANDARD_CHAIN, { outages: 'average', adequacyLoop: 'on', loleTarget: 8 });
    await click(box());
    expect(stored()).toEqual({ outages: 'average', loleTarget: 8 });
  });
});

describe('results of a chain', () => {
  const gap: api.ChainSetting = { ...band, key: 'gapWarnPct', label: 'Warn at a cost difference', value: 2, startingValue: 2, unit: '%', effect: '', below: null, group: 'report' };
  const row = (run: string, about: string): api.ChainRunRow => ({ run, label: run, savedAt: null, chain: 'c', mtRun: 'mt-1', about });
  const figures: api.ChainFigures = { cost: 700000, sheddingCost: 0, shedMwh: 0, emissionsTco2: 12, averagePrice: 30 };
  const seen = (run: string, patch: Partial<api.ChainComparison> = {}): api.ChainComparison => ({
    run, about: '', currency: 'EUR', st: { ...figures, cost: 756667 }, mt: { ...figures, run: 'mt-1', stepHours: 4, commitment: 'off' }, gapPercent: 8.0953, canRerun: true,
    plans: [{ kind: 'yearly_limits', name: 'co2', method: 'target', band: 0.25, unit: 'tCO2', end: 900, plannedEnd: 880, above: 33.3, aboveTime: '2030-01-05 04:00:00', below: 0, belowTime: 'x', percent: 3.7 }],
    warnings: ['ST costs 8.1 % more than MT'], ...patch,
  });
  const job = (status: QueueJob['status']): QueueJob => ({ id: 's1', label: 'Run', status, submittedAt: '', chain: true });

  beforeEach(() => {
    mocked.getChainPaths.mockResolvedValue(info({ settings: [method, band, step, gap] }));
    mocked.getChainRuns.mockResolvedValue({ runs: [row('st-2', 'band 0.5'), row('st-1', 'band 0.25')] });
    mocked.compareChainRun.mockImplementation(async (run) => seen(run));
    mocked.rerunChainSt.mockResolvedValue({ id: 's1', about: '' });
  });

  it('shows the newest run against its MT run, then the chosen one, and compares again when a threshold changes', async () => {
    const root = await show();
    expect(mocked.compareChainRun).toHaveBeenLastCalledWith('st-2');
    for (const text of ['ST costs 8.1 % more than MT', '700,000', '756,667', '+8.10', '33.3 tCO2', '2030-01-05 04:00:00', 'MT (4 h steps)']) expect(root.textContent).toContain(text);
    await click(root.querySelectorAll<HTMLInputElement>('input[type=radio]')[1]);
    expect(mocked.compareChainRun).toHaveBeenLastCalledWith('st-1');
    const before = mocked.compareChainRun.mock.calls.length;
    await enter(field(root, 'Warn at a cost difference'), '10');
    expect(stored()).toEqual({ gapWarnPct: 10 });
    expect(mocked.compareChainRun.mock.calls.length).toBe(before + 1);
  });

  it('shows missing reserve only when a run could have some', async () => {
    const root = await show();
    expect(root.textContent).not.toContain('Reserve missing');
    await mounted?.unmount();
    mocked.compareChainRun.mockImplementation(async (run) => {
      const base = seen(run);
      return { ...base, st: { ...base.st, reserveShortMwh: 2345 }, mt: base.mt && { ...base.mt, reserveShortMwh: 0 } };
    });
    const short = await show();
    const row = Array.from(short.querySelectorAll('tr')).find((r) => r.textContent?.startsWith('Reserve missing'));
    expect(row?.textContent).toBe('Reserve missing02,345MWh');
  });

  it('solves ST again with what is on the tab, without the MT settings, and shows the new run when it is done', async () => {
    const root = await show();
    await enter(field(root, 'Price band of target'), '0.5');
    await setValue(root.querySelector<HTMLSelectElement>('[aria-label="st: Windows"]'), 'month');
    await click(button(root, 'Run ST again'));
    const [run, definition, settings] = mocked.rerunChainSt.mock.calls[0];
    expect([run, settings]).toEqual(['st-2', { method: 'target', band: 0.5 }]);
    expect(definition.stages[3].settings).toEqual({ window: 'month' });
    expect(button(root, 'Run ST again')?.disabled).toBe(true);
    mocked.getChainRuns.mockResolvedValue({ runs: [row('st-3', 'month'), row('st-2', ''), row('st-1', '')] });
    await mounted?.rerender(view([job('done')]));
    expect(mocked.compareChainRun).toHaveBeenLastCalledWith('st-3');
    expect(button(root, 'Run ST again')?.disabled).toBe(false);
  });

  it('shows what LT chose and what the chain costs with it, and applies it on request', async () => {
    mocked.compareChainRun.mockImplementation(async (run) => seen(run, { lt: {
      run: 'lt-1', cost: 1000000, stepHours: 4, commitment: 'off', investment: 450000, chainCost: 1050000, atMostPercent: 5,
      capacities: [{ component: 'generators', name: 'base', carrier: 'coal', before: 0, value: 123.4, unit: 'MW' }],
    } }));
    mocked.applyCapacities.mockResolvedValue({ capacities: [], applied: true });
    const root = await show();
    for (const text of ['123.4', '450,000 EUR', '1,050,000 EUR', 'at most 5.00 %']) expect(root.textContent).toContain(text);
    calls.length = 0;
    await click(button(root, 'Apply capacities'));
    expect(mocked.applyCapacities).toHaveBeenCalledWith('st-2');
    expect(calls).toEqual(['sync', 'refresh']);
  });

  it('shows every investment period with the weighted total, and the capacities in each', async () => {
    const year = { weight: 1, years: 10, investment: 400000, run: 'st-1', mtRun: 'mt-0', cost: 300000, shedMwh: 0, emissionsTco2: 0, mtCost: 299000, gapPercent: 0.334, yearCost: 700000 };
    mocked.getChainRuns.mockResolvedValue({ runs: [{ ...row('st-2', ''), period: 2040 }, { ...row('st-1', ''), period: 2030 }] });
    mocked.compareChainRun.mockImplementation(async (run) => seen(run, {
      periods: {
        period: run === 'st-2' ? 2040 : 2030, total: 1400000, ltCost: 1386000, atMostPercent: 1.01,
        rows: [{ ...year, period: 2030 }, { ...year, period: 2040, weight: 0.5, years: 5, run: 'st-2', yearCost: 1400001 }],
      },
      lt: {
        run: 'lt-1', cost: 1, stepHours: 4, commitment: 'off', investment: 400000, chainCost: 700000, atMostPercent: null,
        capacities: [{ component: 'generators', name: 'late', carrier: 'coal', before: 0, value: 123.4, unit: 'MW', periods: [2040] }],
      },
    }));
    const root = await show();
    for (const text of ['st-2 (2040)', '1,400,000', 'at most 1.01 %', '+0.33 %', 'MT against ST in 2040', 'In 2030', 'one year of 2040']) expect(root.textContent).toContain(text);
    const late = Array.from(root.querySelectorAll('tr')).find((r) => r.textContent?.startsWith('late'));
    expect(Array.from(late?.querySelectorAll('td') ?? []).slice(3, 5).map((c) => c.textContent)).toEqual(['none', '123.4']);
    await click(button(root, 'Show 2030'));
    expect(mocked.compareChainRun).toHaveBeenLastCalledWith('st-1');
    expect(root.textContent).toContain('MT against ST in 2030');
  });

  it('shows mean, error and range over the outage samples, and none when a sample has no solution', async () => {
    const one = { mean: 800123, standardError: 1234, lowest: 750000, highest: 850000 };
    const sample = (n: number, failedWindow: number | null = null): api.OutageSample => ({ ...figures, sample: n, outages: 7, failedWindow });
    const outages: api.ChainOutages = {
      mode: 'samples', seed: 42, shown: 2, units: [], failed: [], samples: [sample(1), sample(2)],
      spread: { cost: one, sheddingCost: one, shedMwh: one, emissionsTco2: null, averagePrice: { ...one, standardError: null }, reserveShortMwh: null },
    };
    mocked.compareChainRun.mockImplementation(async (run) => seen(run, { outages }));
    const root = await show();
    for (const text of ['ST (outage sample 2)', 'ST over 2 outage sample(s)', '800,123', '1,234', '750,000', '850,000', 'mean of the samples']) expect(root.textContent).toContain(text);
    expect(root.textContent).toContain('they were not ranked');
    await mounted?.unmount();
    const place = { rank: 73, unservedMwh: 4321, marginMw: -55 };
    mocked.compareChainRun.mockImplementation(async (run) => seen(run, { outages: { ...outages, pick: 'middle', ranked: 200, samples: [{ ...sample(1), ...place }, sample(2)] } }));
    const placed = await show();
    for (const text of ['PASA ranked 200 samples', 'the middle one of each', 'Rank (1 = hardest)', '73', '4,321', '-55']) expect(placed.textContent).toContain(text);
    await mounted?.unmount();
    mocked.compareChainRun.mockImplementation(async (run) => seen(run, { outages: { ...outages, spread: null, failed: [1], samples: [sample(1, 3), sample(2)] } }));
    const again = await show();
    expect(again.textContent).toContain('1: no solution in window 3');
    expect(again.textContent).not.toContain('Standard error');
  });

  it('shows when the plans were made again and why, and nothing when that was off', async () => {
    const update: api.PlanUpdate = { window: 5, time: '2030-01-05 00:00:00', reason: '99 MW more out in this window than the plan assumed', plans: ['co2'], seconds: 1.26, problem: null };
    const root = await show();
    expect(root.textContent).not.toContain('made again');
    await mounted?.unmount();
    mocked.compareChainRun.mockImplementation(async (run) => seen(run, { updates: [update, { ...update, window: 7, plans: [], problem: 'MT has no solution' }] }));
    const on = await show();
    for (const text of ['Plans made again 1 time(s) in this ST run', '99 MW more out', '1.3', 'the old plans stayed: MT has no solution']) expect(on.textContent).toContain(text);
    await mounted?.unmount();
    mocked.compareChainRun.mockImplementation(async (run) => seen(run, { updates: [] }));
    expect((await show()).textContent).toContain('nothing called for it');
  });

  it('shows every pass of LT and PASA and whether the target is met', async () => {
    const adequacy: api.ChainAdequacy = {
      status: 'rounds', met: false, target: 3, lole: 5.5, used: 2, reserve: { counted: true, peakMw: 80, note: 'PASA kept 80 MW free.' }, samples: 200, seed: 42, peakLoadMw: 1000, credits: [{ component: 'generators', name: 'peaker', credit: 0.95 }],
      passes: [{ pass: 1, requiredMw: null, firmMw: 900, lole: 812, standardError: 9, shortfallMw: 321, investment: 7 },
        { pass: 2, requiredMw: 1221, firmMw: 1221, lole: 5.5, standardError: 1, shortfallMw: 12, investment: 8 }],
    };
    mocked.compareChainRun.mockImplementation(async (run) => seen(run, { adequacy }));
    const root = await show();
    for (const text of ['LOLE 5.5 h per year, target 3, after 2 pass(es)', 'The target is not met: the most LT runs were used', '2 (used)', '812', '1,221', '321', '0.950', 'PASA kept 80 MW free.']) expect(root.textContent).toContain(text);
  });

  it('shows every period of a pass and which one misses the target', async () => {
    const year = (period: number, lole: number, shortfallMw: number, requiredMw: number | null = null) => ({ period, lole, shortfallMw, requiredMw, firmMw: requiredMw, standardError: 1 });
    const adequacy: api.ChainAdequacy = {
      status: 'rounds', met: false, target: 3, lole: 6.5, used: 2, samples: 200, seed: 42, peakLoadMw: 1000, credits: [{ component: 'generators', name: 'peaker', credit: 0.95, period: 2040 }],
      passes: [{ pass: 1, investment: 7, periods: [year(2030, 1, 0), year(2040, 812, 321)] }, { pass: 2, investment: 8, periods: [year(2030, 1, 0), year(2040, 6.5, 12, 1221)] }],
      periods: [{ ...year(2030, 1, 0), met: true, peakLoadMw: 900 }, { ...year(2040, 6.5, 12, 1221), met: false, peakLoadMw: 1000 }],
    };
    mocked.compareChainRun.mockImplementation(async (run) => seen(run, { adequacy }));
    const root = await show();
    for (const text of ['LOLE 1 in 2030, 6.5 in 2040 h per year, target 3 in every period, after 2 pass(es)', 'Missing: 12 MW of firm capacity in 2040.', '2 (used)', '812', '1,221']) expect(root.textContent).toContain(text);
  });

  it('cannot solve ST again when the MT run is gone', async () => {
    mocked.compareChainRun.mockImplementation(async (run) => seen(run, { mt: null, gapPercent: null, canRerun: false, warnings: ['no longer in History'] }));
    const root = await show();
    expect(root.textContent).toContain('no longer in History');
    expect(root.textContent).toContain('no MT run');
    expect(button(root, 'Run ST again')?.disabled).toBe(true);
  });
});

describe('maintenance', () => {
  const row = { component: 'generators', name: 'A', start: '2030-04-01', end: '2030-04-07', share_out: 1, source: 'placed' };
  const placed: outages.MaintenancePlan = {
    rows: [row], placed: 1, method: 'rule', notes: ['a limit is broken'], reserve: { counted: false, peakMw: 0, note: 'The reserve was not counted.' }, peakBefore: 500, peakAfter: 620, applied: false,
    units: [{ component: 'generators', name: 'A', class: 'place', reason: 'states a need', mw: 100, outages: [row] }],
  };

  it('shows where outages would go and writes them only with Apply', async () => {
    mockedOutages.getMaintenance.mockResolvedValue(sheets({ waiting: ['generators A'] }));
    mockedOutages.planMaintenance.mockResolvedValue(placed);
    mockedOutages.placeMaintenance.mockResolvedValue({ ...placed, applied: true });
    const root = await show();
    expect(root.textContent).toContain('1 unit(s) need maintenance and have no dates: generators A.');
    await click(button(root, 'Place maintenance'));
    for (const text of ['2030-04-01 to 2030-04-07', '500 MW before, 620 MW after', 'a limit is broken', 'The reserve was not counted.']) expect(root.textContent).toContain(text);
    expect(mockedOutages.placeMaintenance).not.toHaveBeenCalled();
    calls.length = 0;
    await click(button(root, 'Apply dates'));
    expect(mockedOutages.placeMaintenance).toHaveBeenCalledWith({});
    expect(calls).toEqual(['sync', 'refresh']);
    expect(button(root, 'Apply dates')).toBeFalsy();
  });

  it('says what does not fit, and saves own dates and limits', async () => {
    mockedOutages.getMaintenance.mockResolvedValue(sheets({ schedule: [row] }));
    mockedOutages.planMaintenance.mockRejectedValueOnce(new Error('cannot be placed for U3 (21 days)'));
    mockedOutages.setMaintenance.mockResolvedValue(sheets());
    const root = await show();
    await click(button(root, 'Place maintenance'));
    expect(root.textContent).toContain('cannot be placed for U3 (21 days)');
    expect(button(root, 'Save schedule')).toBeFalsy();
    await setValue(field(root, 'Schedule 1: Source'), '');
    await click(button(root, 'Save schedule'));
    expect(mockedOutages.setMaintenance).toHaveBeenLastCalledWith({ schedule: [{ ...row, source: null }] });
    await click(Array.from(root.querySelectorAll('button')).filter((b) => b.textContent === 'Add row')[1]);
    await setValue(root.querySelector<HTMLSelectElement>('[aria-label="Limits 1: Limit"]'), 'crew');
    await setValue(field(root, 'Limits 1: Most units'), '2');
    await click(button(root, 'Save limits'));
    expect(mockedOutages.setMaintenance).toHaveBeenLastCalledWith({ rules: [{ rule: 'crew', max_units: '2' }] });
  });

  it('LT and PASA are switches of the chain', async () => {
    const root = await show();
    const kept = () => JSON.parse(window.localStorage.getItem(api.CHAIN_DEFINITION_KEY) ?? 'null') as api.ChainDefinition;
    await click(field(root, 'PASA places maintenance'));
    expect(kept().stages.map((s) => s.id)).toEqual(['lt', 'mt', 'st']);
    await click(field(root, 'LT chooses capacities'));
    expect(kept().links.map((l) => l.quantity)).toEqual(['yearly_limits', 'storage_level']);
    await click(field(root, 'LT chooses capacities'));
    await click(field(root, 'PASA places maintenance'));
    expect(kept()).toEqual(api.STANDARD_CHAIN);
  });
});

describe('partial outages', () => {
  it('shows the rows and what a run would refuse, and saves the whole list', async () => {
    const row = { component: 'generators', name: 'A', partial_outage_rate: 0.1, partial_outage_capacity_pu: null, partial_outage_repair_hours: null };
    mockedOutages.getPartialOutages.mockResolvedValue({ rows: [row], problem: 'generators A: needs partial_outage_capacity_pu' });
    mockedOutages.setPartialOutages.mockResolvedValue({ rows: [], problem: null });
    const root = await show();
    expect(root.textContent).toContain('A run would stop. generators A: needs partial_outage_capacity_pu');
    calls.length = 0;
    await setValue(field(root, 'Partial outages 1: Capacity left'), '0.6');
    await click(button(root, 'Save partial outages'));
    expect(mockedOutages.setPartialOutages).toHaveBeenCalledWith([{ ...row, partial_outage_capacity_pu: '0.6' }]);
    expect(calls).toEqual(['sync', 'refresh']);
  });
});

describe('transmission limits in PASA', () => {
  const regions: api.PasaRegions = {
    method: 'column', column: 'zone', cuts: 3, note: '2 regions, 3 cut(s).',
    regions: [{ name: 'north', buses: ['n1', 'n2'], peakLoadMw: 50, capacityMw: 150, storageMw: 0 }, { name: 'south', buses: ['s1'], peakLoadMw: 100, capacityMw: 60, storageMw: 5 }],
    ties: [{ from: 'north', to: 'south', mw: 80, backMw: 30, assets: ['tie'] }],
  };
  const network: api.PasaNetwork = {
    ...regions, regions: regions.regions.map((r, i) => ({ ...r, lole: i * 876, unservedMwh: i * 17520 })), oneBusLole: 0.25,
    binding: [{ regions: ['south'], all: false, lole: 876, unservedMwh: 17520, importMw: 80, assets: ['tie'] }, { regions: ['north', 'south'], all: true, lole: 1, unservedMwh: 2, importMw: null, assets: [] }],
  };
  const specs: api.ChainSetting[] = [
    { ...method, key: 'pasaNetwork', label: 'Limits', value: 'off', startingValue: 'off', choices: ['off', 'column', 'auto'], group: 'network' },
    { ...method, key: 'pasaRegionColumn', label: 'Region column', value: '', startingValue: '', choices: [], text: true, group: 'network' },
    { ...band, key: 'pasaRegions', label: 'Number of regions', value: 5, startingValue: 5, effect: '', min: 1, below: null, whole: true, group: 'network' },
  ];

  it('shows the setting that counts, keeps it in the project and reads the regions with it', async () => {
    mocked.getChainPaths.mockResolvedValue(info({ settings: [method, band, step, ...specs] }));
    mocked.getPasaRegions.mockResolvedValue(regions);
    const root = await show();
    expect([field(root, 'Region column'), field(root, 'Number of regions')]).toEqual([null, null]);
    await setValue(root.querySelector<HTMLSelectElement>('[aria-label="Limits"]'), 'auto');
    expect([field(root, 'Region column'), !!field(root, 'Number of regions')]).toEqual([null, true]);
    await setValue(root.querySelector<HTMLSelectElement>('[aria-label="Limits"]'), 'column');
    await enter(field(root, 'Region column'), 'zone');
    expect(stored()).toEqual({ pasaNetwork: 'column', pasaRegionColumn: 'zone' });
    calls.length = 0;
    await click(button(root, 'Show regions'));
    expect(calls).toEqual(['sync']);
    expect(mocked.getPasaRegions).toHaveBeenLastCalledWith({ pasaNetwork: 'column', pasaRegionColumn: 'zone' });
    for (const text of ['2 regions, 3 cut(s).', 'n1, n2', 'north to south']) expect(root.textContent).toContain(text);
    mocked.getPasaRegions.mockRejectedValue(new Error('no values in a column'));
    await click(button(root, 'Show regions'));
    expect(root.querySelector('[role="alert"]')?.textContent).toContain('no values in a column');
  });

  it('shows the unserved load of each region and what limits supply', async () => {
    const root = (mounted = await mount(<NetworkResult network={network} period={2040} />)).container;
    for (const text of ['2040: 2 regions, 3 cut(s).', 'LOLE would be 0.25 h per year', '17,520', '876', 'The whole system: no tie limits']) expect(root.textContent).toContain(text);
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

describe('water values from inflow scenarios', () => {
  const water: api.WaterValues = {
    scenarios: [{ name: 'dry', probability: 0.25, sameAs: null, cost: 1000, shedMwh: 0 }, { name: 'normal', probability: 0.75, sameAs: '', cost: 540, shedMwh: 0 }],
    storages: [
      { name: 'R', unit: 'MWh', reason: null, mean: 72.5, low: 30, high: 200, deviation: 73.6, largestDeviation: 80, scenarios: [200, 30] },
      { name: 'lake', unit: '1000 m3', reason: 'holds water', mean: 5, low: 5, high: 5, deviation: 0, largestDeviation: 0, scenarios: [5, 5] },
    ],
  };

  it('keeps the setting in the project and stays quiet about missing scenarios while it is off', async () => {
    mocked.getChainPaths.mockResolvedValue(info({ settings: [method, band, step, { ...method, key: 'inflowScenarios', label: 'Several inflows', startingValue: 'off', choices: ['off', 'on'], group: 'water' }] }));
    const root = await show();
    expect(root.textContent).not.toContain('No inflow scenario is stated');
    await setValue(root.querySelector<HTMLSelectElement>('[aria-label="Several inflows"]'), 'on');
    expect(stored()).toEqual({ inflowScenarios: 'on' });
    expect(root.textContent).toContain('A run would stop. No inflow scenario is stated');
  });

  it('shows the probabilities and the water, and writes rows, years and series through the backend', async () => {
    const rows = [{ name: 'dry', source: 'model', probability: 1, factor: 0.5 }, { name: 'own', source: 'series', probability: 3 }];
    mocked.getInflowScenarios.mockResolvedValue(inflow({
      rows, used: [{ name: 'dry', probability: 0.25 }, { name: 'own', probability: 0.75 }], years: [2029, 2030], leftover: ['old'], problem: null,
      inflow: [{ name: 'R', period: 2030, unit: 'MWh', model: 12000, scenarios: { dry: 6000, own: 12000 } }, { name: 'R', period: 2040, unit: 'MWh', model: 9000, scenarios: { dry: 4500 } }],
    }));
    mocked.setInflowScenarios.mockResolvedValue(inflow());
    const root = await show();
    expect(root.textContent).toContain('dry (25 %)');
    expect(root.textContent).toContain('6,000');
    expect(root.textContent).toContain('R (2040)9,0004,500-');
    calls.length = 0;
    await setValue(field(root, 'Inflow scenarios 1: Factor'), '0.7');
    await click(button(root, 'Save inflow scenarios'));
    expect(mocked.setInflowScenarios).toHaveBeenLastCalledWith({ rows: [{ ...rows[0], factor: '0.7' }, rows[1]] });
    expect(calls).toEqual(['sync', 'refresh']);
    await click(button(root, 'Add one per year in the model'));
    expect(mocked.setInflowScenarios).toHaveBeenLastCalledWith({ rows: [...rows, { name: '2029', source: 'year', year: 2029 }, { name: '2030', source: 'year', year: 2030 }] });
    await click(button(root, 'Start the series of own'));
    expect(mocked.setInflowScenarios).toHaveBeenLastCalledWith({ startSeries: 'own' });
    await click(button(root, 'Delete the series of old'));
    expect(mocked.setInflowScenarios).toHaveBeenLastCalledWith({ removeSeries: ['old'] });
  });

  const sddp: api.SddpReport = {
    status: 'converged', iterations: 2, bound: 540000, mean: 541000, halfWidth: 900, confidence: 0.95, gapPercent: 0.185, exact: false, paths: 200, missed: 0,
    bounds: [500000, 540000], forward: [700000, 541000], stages: 2, outcomes: [{ name: 'dry', probability: 0.25 }, { name: 'normal', probability: 0.75 }], cuts: 3, seconds: 0.4,
    storages: [{ name: 'R', unit: 'MWh', reason: null, capacity: 25000, value: 28, valueLow: 0, valueHigh: 200, level: 7000, levelLow: 0, levelP10: 100, levelP90: 9000, levelHigh: 12000 }],
  };

  it('shows the settings of SDDP only when it is chosen', async () => {
    const which = { ...method, key: 'inflowScenarios', label: 'Several inflows', startingValue: 'off', choices: ['off', 'on', 'sddp'], group: 'water' as const };
    mocked.getChainPaths.mockResolvedValue(info({ settings: [method, band, step, which, { ...step, key: 'sddpStageHours', label: 'Stage length', startingValue: 168, group: 'sddp' as const }] }));
    const root = await show();
    expect(field(root, 'Stage length')).toBeNull();
    await setValue(root.querySelector<HTMLSelectElement>('[aria-label="Several inflows"]'), 'sddp');
    await enter(field(root, 'Stage length'), '24');
    expect(stored()).toEqual({ inflowScenarios: 'sddp', sddpStageHours: 24 });
  });

  it('shows how SDDP converged, the range of levels, and the future cost of one storage', async () => {
    const line = [28, 0];
    mocked.getWaterPoints.mockResolvedValue({
      run: 'mt-1', currency: 'EUR', scenarios: water.scenarios, storages: [],
      sddp: { ...sddp, storages: [{
        ...sddp.storages[0], times: ['2030-01-01T00:00:00', '2030-01-05T04:00:00'], value: line, valueLow: line, valueHigh: line, level: line, levelLow: line, levelP10: line, levelP90: line, levelHigh: line,
        curves: [{ time: '2030-01-05T04:00:00', points: [{ level: 0, cost: 800000, value: 50 }, { level: 10000, cost: 300000, value: 0 }] }],
      }] },
    });
    mounted = await mount(<WaterResult run="st-1" water={{ ...water, method: 'price', sddp }} currency="EUR" />);
    const root = mounted.container;
    expect(root.textContent).toContain('Converged after 2 iteration(s)');
    expect(root.textContent).toContain('541,000 ± 900 (95 %)');
    expect(root.textContent).toContain('100 to 9,000');
    expect(root.textContent).toContain('used the mean level and value of SDDP');
    await click(root.querySelector<HTMLButtonElement>('[aria-label="Show SDDP of R over time"]'));
    expect(root.querySelector('[aria-label="Future cost of R by level"]')).not.toBeNull();
    expect(root.textContent).toContain('50 EUR when empty');
  });

  it('shows the value in each scenario, the mean and the spread, and one storage over time', async () => {
    mocked.getWaterPoints.mockResolvedValue({
      run: 'mt-1', currency: 'EUR', scenarios: water.scenarios,
      storages: [{ name: 'R', unit: 'MWh', reason: null, times: ['2030-01-01T00:00:00'], mean: [72.5], low: [30], high: [200], deviation: [73.6], scenarios: [[200], [30]] }],
    });
    mounted = await mount(<WaterResult run="st-1" water={{ ...water, method: 'target' }} currency="EUR" />);
    const root = mounted.container;
    expect(root.textContent).toContain('normal same inflow as the model');
    expect(root.textContent).toContain('73.6 (at most 80)');
    expect(root.textContent).toContain('No plan: holds water');
    expect(root.textContent).toContain('EUR/1000 m3');
    expect(root.textContent).toContain('With the method price the mean value alone guides it');
    await click(root.querySelector<HTMLButtonElement>('[aria-label="Show R over time"]'));
    expect(mocked.getWaterPoints).toHaveBeenCalledWith('st-1', 'R');
    expect(root.querySelector('[aria-label="Value of water of R over time"]')).not.toBeNull();
  });

  it('reads the values of an MT run that solved scenarios', async () => {
    mocked.getMadePlan.mockResolvedValue({ ...made, hasWaterValues: true });
    mocked.getWaterValues.mockResolvedValue({ ...water, currency: 'EUR' });
    const root = await show();
    expect(mocked.getWaterValues).toHaveBeenCalledWith('mt-1');
    expect(root.textContent).toContain('Value of water by inflow scenario');
  });
});
