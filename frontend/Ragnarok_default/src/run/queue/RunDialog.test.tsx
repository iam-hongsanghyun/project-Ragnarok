/**
 * The run box: one thing to solve, the one of the open page if it can run; a grey row says why and leads to its page; the second page has only the
 * conditions that the choice takes, and nothing leaves the box before a button that starts, queues or stores.
 */
import React from 'react';
import { readdirSync, readFileSync, statSync } from 'fs';
import { join } from 'path';
import { afterEach, describe, expect, it, jest } from '@jest/globals';
import { button, click, mount, settle, stubFetch, type Mounted } from 'app/testing/dom';
import { placeOf } from 'app/shell/tabs/registry';
import { RunDialog, type RunDialogProps } from './RunDialog';
import { useRunBox } from './useRunBox';
import { advancedWithBlocks, withBlocks, type OpenPage, type RunChoiceList, type RunChoiceRow } from 'app/run_settings/logic/runChoice';

jest.mock('app/charts/echarts/useEChart', () => ({ useEChart: () => ({ current: null }) }));

const realFetch = globalThis.fetch;
let mounted: Mounted | null = null;
afterEach(async () => { await mounted?.unmount(); mounted = null; globalThis.fetch = realFetch; });

const row = (id: string, item: string, over: Partial<RunChoiceRow> = {}): RunChoiceRow => ({
  id, label: id, hint: '', chosen: false, accepted: true, available: true, reasons: [], place: `Page of ${id}`, item, way: 'queue', notes: [], without: {}, ...over,
});
const NO_LP = 'It solves no optimisation problem.';

/** What the backend answers: the site does not take rolling, MGA does not go with rolling, the stages are missing something, and power flow has no LP file. */
function answer(solve: string | null, chosen: string[]): RunChoiceList {
  const site = solve === 'procurement';
  const clash = site && chosen.includes('rolling') ? 'The site does not take rolling.' : '';
  const both = 'MGA does not go with rolling.';
  return {
    solve, several: solve ? [] : ['procurement', 'power-flow'], with: chosen, ok: !!solve && !clash,
    reasons: solve ? [clash].filter(Boolean) : ['A run solves one thing, and two are switched on.'], problems: [], left: [],
    what: [
      row('grid', 'window'), row('procurement', 'procurementSite'),
      row('stages', 'Chain', { available: false, reasons: ['No stage is defined.'], way: 'chain' }),
      row('flow', 'Flow', { way: 'flow', without: { dryRun: 'x', forceLp: 'x', exportLp: 'x', queueNext: 'x', scenario: 'x' } }),
      row('power-flow', 'powerflow', { without: { exportLp: NO_LP, forceLp: NO_LP } }),
    ],
    how: [row('rolling', 'rolling', site ? { accepted: false, available: false, reasons: ['The site does not take rolling.'] } : {})],
    add: [row('mga', 'mga', chosen.includes('rolling') ? { available: false, reasons: [both] } : {})], model: [{ id: 'carbon-price', label: 'Carbon price', holds: '30 per t', place: '', item: 'carbon' }],
    options: solve === 'procurement' ? { procurementConfig: { enabled: true } } : {},
  };
}

const FLOW_PLAN = {
  flowName: 'Grid and site', loops: [],
  steps: [{ kind: 'base', status: 'cached' }, { kind: 'solve', status: 'cached' }, { kind: 'solve', status: 'stale', waitsFor: [] }, { kind: 'solve', status: 'stale', waitsFor: ['a'] }],
};

const conditions: RunDialogProps['conditions'] = {
  activeScenarioLabel: 'Base', activeConstraintCount: 0, snapshotStart: 0, snapshotEnd: 24,
  pathwayConfig: { enabled: false, periods: [] } as unknown as RunDialogProps['conditions']['pathwayConfig'],
  rollingConfig: { enabled: false } as unknown as RunDialogProps['conditions']['rollingConfig'],
  samplingConfig: { enabled: false } as unknown as RunDialogProps['conditions']['samplingConfig'],
};

function Box({ page, handlers, dryRun = false }: { page: OpenPage | null; handlers: Partial<RunDialogProps>; dryRun?: boolean }) {
  const box = useRunBox({ sync: async () => {}, openPage: () => page, functionOfItem: (i) => placeOf(i)?.fn.id, saved: { forceLp: false, dryRun } });
  const none = () => {};
  return (
    <>
      <button onClick={() => box.openBox()}>Run</button>
      <RunDialog box={box} conditions={conditions} onOpenItem={none} onRun={none} onQueueNext={none} onAddScenario={none} onExportLp={none} {...handlers} />
    </>
  );
}

async function openOn(page: OpenPage | null, handlers: Partial<RunDialogProps> = {}, dryRun = false, own: [string | null, string[]] = ['grid', []]) {
  const calls = stubFetch((url) => {
    const query = new URL(url, 'http://x').searchParams;
    if (url.includes('/api/flow')) return { json: { plan: FLOW_PLAN } };
    return { json: answer(query.get('solve') ?? own[0], query.has('with') ? query.getAll('with').filter(Boolean) : own[1]) };
  });
  mounted = await mount(<Box page={page} handlers={handlers} dryRun={dryRun} />);
  await click(button(mounted.container, 'Run'));
  await settle(); await settle();
  return { c: mounted.container, calls };
}
const input = (c: HTMLElement, id: string) => c.querySelector<HTMLInputElement>(`[data-run-choice="${id}"] input`)!;

describe('the choice', () => {
  it('has the function of the open page if it can run, else the grid', async () => {
    const { c } = await openOn({ fn: 'market/procurement', item: 'procurementOffers' });
    expect(input(c, 'procurement').checked).toBe(true);
    await mounted!.unmount();
    const other = await openOn({ fn: 'structure/stages', item: 'Chain' });
    expect(input(other.c, 'stages').checked).toBe(false);
    expect(input(other.c, 'grid').checked).toBe(true);
  });

  it('is one of one list, with the reason and the way to the page of what cannot be chosen', async () => {
    const onOpenItem = jest.fn();
    const { c } = await openOn(null, { onOpenItem });
    expect([...c.querySelectorAll('.run-choices input')].every((i) => (i as HTMLInputElement).type === 'radio')).toBe(true);
    expect(c.querySelector('[data-run-choice="rolling"]')).toBeNull();
    await click(input(c, 'procurement'));
    expect(c.querySelectorAll('.run-choices input:checked').length).toBe(1);
    await click(button(c, 'Open Page of stages'));
    expect(onOpenItem).toHaveBeenCalledWith('Chain');
  });

  it('is left to the user when the project has two things to solve on', async () => {
    const { c } = await openOn({ fn: 'market/procurement', item: 'procurementSite' }, {}, false, [null, []]);
    expect(c.querySelectorAll('.run-choices input:checked').length).toBe(0);
    expect(c.textContent).toContain('two are switched on');
    expect(button(c, 'Next')?.disabled).toBe(true);
    await click(input(c, 'power-flow'));
    expect(button(c, 'Next')?.disabled).toBe(false);
  });
});

describe('the conditions', () => {
  it('are those the choice takes, and exclude each other with the reason', async () => {
    const { c } = await openOn(null);
    await click(button(c, 'Next'));
    await click(input(c, 'rolling'));
    expect(input(c, 'mga').disabled).toBe(true);
    expect(c.querySelector('[data-run-choice="mga"]')?.textContent).toContain('MGA does not go with rolling.');
    await click(input(c, 'rolling'));
    expect(input(c, 'mga').disabled).toBe(false);
    await click(button(c, 'Back'));
    await click(input(c, 'procurement'));
    await click(button(c, 'Next'));
    expect(c.querySelector('[data-run-choice="rolling"]')).toBeNull(); // not taken
  });

  it('show one that is on and not taken, and hold the run back until it is taken back', async () => {
    const { c } = await openOn(null, {}, false, ['grid', ['rolling']]);
    await click(input(c, 'procurement'));
    await click(button(c, 'Next'));
    expect(c.querySelector('[data-run-choice="rolling"]')?.textContent).toContain('The site does not take rolling.');
    expect(button(c, 'Run model')?.disabled).toBe(true);
    await click(input(c, 'rolling'));
    expect(button(c, 'Run model')?.disabled).toBe(false);
  });

  it('of a Flow are its name and how much there is to solve', async () => {
    const onRun = jest.fn();
    const { c } = await openOn({ fn: 'run/flow', item: 'Flow' }, { onRun });
    expect(input(c, 'flow').checked).toBe(true);
    await click(button(c, 'Next'));
    await settle();
    expect(c.querySelector('[data-flow-plan]')?.textContent).toContain('Grid and site2 of 3 solve(s)');
    expect(c.querySelector('[data-run-choice]')).toBeNull();
    expect(['Export LP', 'Dry run', 'Queue next Run', 'Add as Scenario'].map((name) => button(c, name))).toEqual([null, null, null, null]);
    await click(button(c, 'Cancel'));
    await click(button(c, 'Run'));
    await settle(); await settle();
    await click(input(c, 'grid')); // a condition of a box that was closed does not come back
    await click(button(c, 'Next'));
    await click(input(c, 'rolling'));
    await click(button(c, 'Cancel'));
    await click(button(c, 'Run'));
    await settle(); await settle();
    await click(input(c, 'grid'));
    await click(button(c, 'Next'));
    expect(input(c, 'rolling').checked).toBe(false);
    await click(button(c, 'Back'));
    await click(input(c, 'flow'));
    await click(button(c, 'Next'));
    await settle();
    await click(button(c, 'Run Flow'));
    expect(onRun).toHaveBeenCalledWith(expect.objectContaining({ solve: 'flow', way: 'flow' }));
  });

  it('start the choice they name, and Back keeps it', async () => {
    const onRun = jest.fn();
    const { c } = await openOn({ fn: 'market/procurement', item: 'procurementSite' }, { onRun });
    await click(button(c, 'Next'));
    expect(c.querySelector('h2')?.textContent).toBe('procurement');
    await click(button(c, 'Back'));
    expect(input(c, 'procurement').checked).toBe(true);
    await click(button(c, 'Next'));
    await click(button(c, 'Run model'));
    expect(onRun).toHaveBeenCalledWith({ solve: 'procurement', with: [], way: 'queue', blocks: { procurementConfig: { enabled: true } }, forceLp: false, dryRun: false });
  });

  it('leave out what the choice has not, with the reason, and export is held while one runs', async () => {
    const onExportLp = jest.fn();
    const { c } = await openOn(null, { onExportLp });
    await click(button(c, 'Next'));
    await click(button(c, 'Export LP'));
    expect(onExportLp).toHaveBeenCalledTimes(1);
    await click(button(c, 'Back'));
    await click(input(c, 'power-flow'));
    await click(button(c, 'Next'));
    expect(button(c, 'Export LP')).toBeNull();
    expect(button(c, 'Force LP')).toBeNull();
    expect(c.textContent).toContain(`Export LP: ${NO_LP}`);
    await mounted!.unmount();
    const busy = await openOn(null, { exportLpBusy: true });
    await click(button(busy.c, 'Next'));
    expect(button(busy.c, 'Export LP')?.disabled).toBe(true);
  });

  it('Cancel on either page starts nothing, and what was set is forgotten', async () => {
    const onRun = jest.fn();
    const { c, calls } = await openOn(null, { onRun });
    await click(input(c, 'procurement'));
    await click(button(c, 'Cancel'));
    expect(c.querySelector('[role="dialog"]')).toBeNull();
    await click(button(c, 'Run'));
    await settle(); await settle();
    expect(input(c, 'grid').checked).toBe(true);
    await click(button(c, 'Next'));
    await click(button(c, 'Dry run'));
    expect(button(c, 'Validate')).not.toBeNull();
    await click(button(c, 'Cancel'));
    await click(button(c, 'Run'));
    await settle(); await settle();
    await click(button(c, 'Next'));
    expect(button(c, 'Run model')).not.toBeNull();
    expect(onRun).not.toHaveBeenCalled();
    expect(calls.every((call) => call.url.includes('/api/session/run-choices'))).toBe(true); // only reads
  });
});

it('puts a choice over the settings without losing what a page has set', () => {
  const preset = { rollingConfig: { enabled: false, window: 'month' }, reserveConfig: { enabled: true } };
  const out = withBlocks(preset as never, { rollingConfig: { enabled: true }, chainRun: true }) as unknown as typeof preset;
  expect(out).toEqual({ rollingConfig: { enabled: true, window: 'month' }, reserveConfig: { enabled: true } });
  const now = { iterativeExpansion: { enabled: true, minIterations: 3 } } as never;
  expect(advancedWithBlocks(now, { iterativeExpansion: null, twoStage: { enabled: true } }, () => { throw new Error('not needed'); }))
    .toEqual({ iterativeExpansion: { enabled: false, minIterations: 3 }, twoStage: true });
});

it('every row of the backend leads to a page of the menu', () => {
  const backend = join(__dirname, '../../../../../backend');
  const hooks = (dir: string): string[] => readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    if (name === 'tests' || name === 'data' || name === '__pycache__') return [];
    if (statSync(path).isDirectory()) return hooks(path);
    return name === 'hooks.py' ? [path] : [];
  });
  const items = hooks(backend).flatMap((path) => {
    const text = readFileSync(path, 'utf-8');
    return text.includes('mh.RunChoice(') ? [...text.matchAll(/item="(\w+)"/g)].map((m) => m[1]) : [];
  });
  expect(items.length).toBeGreaterThan(20);
  expect(items.filter((item) => !placeOf(item))).toEqual([]);
});
