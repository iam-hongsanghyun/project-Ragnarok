/** Cases on the Flow screen: adding by drop and by button, the window with the page of Procurement in its frame, Compare, and what Save and Cancel do. */
import React, { act } from 'react';
import { afterEach, beforeEach, describe, expect, it, jest } from '@jest/globals';
import { button, click, mount, setValue, settle, stubFetch, type Mounted } from 'app/testing/dom';
import type { FrameOfCase } from 'app/place/place';
import { FUNCTIONS } from 'app/shell/tabs/registry';
import { FlowView } from '../FlowView';
import { mustChoose, renameCase, runsOfCases, savedFromWindow, withoutBranches } from '../logic/cases';
import type { FlowCase, FlowDefinition, FlowNode } from '../logic/types';
import { CaseWindow } from './CaseWindow';

// Taken from the menus, not from the folder of the function.
const procurementMenu = FUNCTIONS.find((f) => f.id === 'market/procurement')!;
const node = (id: string, kind: FlowNode['kind'], groupId: string, parentId: string | null, params = {}, name = id): FlowNode => ({ id, name, kind, groupId, parentId, order: 0, params, sideFeeds: [], cache: {} });
const held = (id: string, name: string, price?: number): FlowCase => ({ id, name, kept: null, settings: {}, changes: price ? [{ sheet: 'RAGNAROK_BuyOffers', key: { offer: 'PPA' }, op: 'change', values: { price } }] : [] });
const group = (id: string, more = {}) => ({ id, name: id, kind: 'group' as const, collapsed: false, parentLoopId: null, loop: null, ...more });
const flowOf = (cases: FlowCase[]): FlowDefinition => ({
  version: 1, id: 'f', name: 'F', description: '',
  groups: [group('base'), group('mod', { name: 'Procurement', module: 'market/procurement', cases }), group('solve')],
  nodes: [node('b', 'base', 'base', null), ...cases.flatMap((c) => [node(`n-${c.id}`, 'case', 'mod', 'b', { caseId: c.id }, c.name), node(`s-${c.id}`, 'solve', 'solve', `n-${c.id}`, { solves: 'procurement' })])],
});
const PLAN = { flowId: 'f', flowName: 'F', totalSteps: 1, cachedCount: 0, staleCount: 1, variables: {}, steps: [], solves: { total: 2, toRun: 2 }, cases: [] };
const OFFER = { offer: 'PPA', price: 60, max_mw: 8, kind: 'delivered', structure: 'fixed' };

let m: Mounted | null = null;
beforeEach(() => { localStorage.clear(); });
afterEach(async () => { await m?.unmount(); m = null; document.body.innerHTML = ''; jest.restoreAllMocks(); });
const waitFor = async (found: () => unknown) => { for (let i = 0; i < 40 && !found(); i += 1) await settle(); if (!found()) throw new Error(`not there: ${document.body.textContent?.slice(0, 600)}`); };
const inBody = (label: string | RegExp) => button(document.body, label);
const field = (label: string) => document.body.querySelector<HTMLInputElement>(`[aria-label="${label}"]`);

describe('the Flow with cases', () => {
  const two = flowOf([held('a', 'Low'), held('c', 'High')]);
  it('takes away what hangs below a case, and a module without cases', () => {
    const one = withoutBranches(two, ['n-a']);
    expect(one.removed.map((n) => n.id)).toEqual(['n-a', 's-a']);
    expect(one.flow.groups[1].cases!.map((c) => c.id)).toEqual(['c']);
    expect(withoutBranches(one.flow, ['n-c']).flow.groups.map((g) => g.id)).toEqual(['base', 'solve']);
  });
  it('asks for the box above only where there are several', () => {
    expect(mustChoose(flowOf([]))).toBe(false);
    expect(mustChoose(two)).toBe(true); // two cases stand in the last band
    expect(mustChoose(two, 'mod')).toBe(false); // all cases hang under one box
  });
  it('saves the cases of the window into the Flow as it is now', () => {
    const draft = { ...flowOf([held('a', 'Low', 50), held('c', 'High')]) };
    const now = { ...two, name: 'Renamed', nodes: two.nodes.map((n) => (n.id === 's-a' ? { ...n, cache: { default: { status: 'done', runName: 'r1' } } } : n)) } as FlowDefinition;
    const saved = savedFromWindow(now, two, draft, 'mod');
    expect(saved.name).toBe('Renamed');
    expect(saved.nodes.find((n) => n.id === 's-a')!.cache.default.runName).toBe('r1');
    expect(saved.groups[1].cases![0].changes).toHaveLength(1);
    expect(() => savedFromWindow({ ...now, groups: [] }, two, draft, 'mod')).toThrow('no place to save to');
    expect(runsOfCases(saved, 'mod', null).map((r) => [r.label, r.runName])).toEqual([['Low', 'r1'], ['High', null]]);
  });
  it('renames a case in all its places', () => {
    const next = renameCase(two, 'mod', 'a', 'Cheap');
    expect([next.groups[1].cases![0].name, next.nodes.find((n) => n.id === 'n-a')!.name]).toEqual(['Cheap', 'Cheap']);
  });
});

describe('the module list', () => {
  const answer = (url: string) => ({
    json: url.includes('/flow/modules?') ? { modules: [{ id: 'market/procurement', label: 'Procurement', place: ['Market', 'Procurement'], experimental: false, solves: 'procurement' }], solveChoices: [] }
      : url.endsWith('/flow/modules') ? { flow: flowOf([held('a', 'Case 1')]), plan: PLAN } : { saved: true, flow: flowOf([]), plan: PLAN, assumptions: [] },
  });
  it('adds a module with the button, and where one is dropped', async () => {
    const calls = stubFetch(answer);
    m = await mount(<FlowView />);
    await waitFor(() => m!.container.querySelector('[data-flow-module="market/procurement"] button'));
    await click(m.container.querySelector('[data-flow-module="market/procurement"] button'));
    await settle();
    expect(calls.filter((c) => c.url.endsWith('/flow/modules')).map((c) => [c.body.module, c.body.under])).toEqual([['market/procurement', undefined]]);
    expect(m.container.querySelector('[data-flow-group="mod"]')).not.toBeNull();
    await click(m.container.querySelector('[data-flow-group="mod"]'));
    const box = m.container.querySelector('[data-flow-node="n-a"]')!;
    expect(box.textContent).toContain('As the project');
    const drop = new Event('drop', { bubbles: true, cancelable: true });
    Object.defineProperty(drop, 'dataTransfer', { value: { types: ['application/x-ragnarok-module'], getData: () => 'market/procurement' } });
    await act(async () => { box.dispatchEvent(drop); });
    await settle();
    expect(calls.filter((c) => c.url.endsWith('/flow/modules')).slice(-1)[0].body.under).toEqual(['n-a']);
  });
});

describe('the window of a case', () => {
  const opened = flowOf([held('a', 'Low', 50), held('c', 'High')]);
  const collected = flowOf([held('a', 'Low', 40), held('c', 'High')]);
  const setup = async (view: 'inputs' | 'compare' = 'inputs', answer = collected) => {
    const calls = stubFetch((url) => {
      if (url.includes('/place/open')) return { json: { place: 'flowcase-1', base: { RAGNAROK_BuyOffers: [OFFER] }, problems: [], notes: ['A note of the case.'] } };
      if (url.includes('/place/collect')) return { json: { flow: answer, plan: PLAN } };
      if (url.includes('/cases/change')) return { json: { flow: collected, plan: PLAN } };
      if (url.includes('/cases/compare')) {
        return { json: { cases: [{ id: 'a', name: 'Low', keptAt: null, problems: [], notes: [] }, { id: 'c', name: 'High', keptAt: null, problems: [], notes: [] }], series: [], settings: [],
          tables: [{ sheet: 'RAGNAROK_BuyOffers', whole: false, differs: [], rows: [{ row: { offer: 'PPA' }, label: 'PPA', there: { project: true, a: true, c: true }, stored: { a: 'change' },
            cells: [{ column: 'price', project: 60, cases: { a: 50, c: 60 }, stored: ['a'], differs: ['a'] }] }] }] } };
      }
      return { json: {} };
    });
    const onSave = jest.fn<(f: FlowDefinition) => void>();
    const onClose = jest.fn();
    m = await mount(<CaseWindow flow={opened} groupId="mod" caseId="a" view={view} menu={procurementMenu} onSave={onSave} onClose={onClose} />);
    return { calls, onSave, onClose };
  };
  /** The app in the frame, as far as the window talks to it. */
  const appInFrame = async (hasDraft = false) => {
    await waitFor(() => document.body.querySelector('iframe'));
    const frame = document.body.querySelector('iframe')!;
    const app = { flush: jest.fn(async () => undefined), hasDraft: () => hasDraft, open: jest.fn() };
    (frame.contentWindow as Window).ragnarokCase = app;
    const tell = async (news: object) => { await act(async () => { frame.dispatchEvent(new CustomEvent('ragnarok-case', { detail: news })); }); await settle(); };
    return { frame, app, tell };
  };

  it('opens the page of the function on the copy, and takes its edits over on Save', async () => {
    const { calls, onSave, onClose } = await setup();
    const { frame, app, tell } = await appInFrame();
    expect(new URL(frame.src).search).toBe('?session=flowcase-1&function=market%2Fprocurement');
    expect((frame as unknown as FrameOfCase).caseBase).toEqual({ RAGNAROK_BuyOffers: [OFFER] });
    expect(document.body.textContent).toContain('A note of the case.');
    expect((inBody('Save') as HTMLButtonElement).disabled).toBe(true);
    await tell({ what: 'ready' });
    // what the pages wrote while they opened is no edit
    expect(calls.filter((c) => c.url.endsWith('/place/begin')).map((c) => c.body.place)).toEqual(['flowcase-1']);
    await tell({ what: 'page', functionId: 'model/editor' });
    await click(inBody('Back to Procurement'));
    expect(app.open).toHaveBeenCalledWith('market/procurement');
    await tell({ what: 'refused', text: 'This cannot be done in a case: a run.' });
    expect(document.body.querySelector('[role="alert"]')!.textContent).toContain('cannot be done in a case');
    await click(inBody('Save'));
    await waitFor(() => onClose.mock.calls.length > 0);
    expect(app.flush).toHaveBeenCalled();
    expect(onSave).toHaveBeenCalledWith(collected);
  });

  it('asks once before it drops a change, also after Escape', async () => {
    const { onSave, onClose } = await setup();
    const { tell } = await appInFrame(true);
    await tell({ what: 'ready' });
    await tell({ what: 'escape' });
    await waitFor(() => inBody('Discard'));
    expect(onClose).not.toHaveBeenCalled();
    await click(inBody('Go on editing'));
    expect(inBody('Discard')).toBeNull();
    await click(inBody('Cancel'));
    await waitFor(() => inBody('Discard'));
    await click(inBody('Discard'));
    expect(onClose).toHaveBeenCalledTimes(1);
    expect(onSave).not.toHaveBeenCalled();
  });

  it('edits a cell in Compare and closes without a question when nothing was changed', async () => {
    const { calls, onClose } = await setup('compare');
    await waitFor(() => field('PPA, price, High'));
    await click(inBody('Cancel'));
    await waitFor(() => onClose.mock.calls.length > 0);
    await setValue(field('PPA, price, High'), '70');
    await act(async () => { field('PPA, price, High')!.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true })); });
    await settle();
    const sent = calls.find((c) => c.url.includes('/cases/change'))!;
    expect([sent.body.caseId, sent.body.changes]).toEqual(['c', [{ sheet: 'RAGNAROK_BuyOffers', row: { offer: 'PPA' }, values: { price: 70 } }]]);
    await click(field('Take back PPA, price, Low'));
    expect(calls.filter((c) => c.url.includes('/cases/change')).slice(-1)[0].body.takeBack).toEqual([{ sheet: 'RAGNAROK_BuyOffers', row: { offer: 'PPA' }, column: 'price' }]);
  });
});
