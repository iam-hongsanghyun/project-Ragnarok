/** The graph of a part: where its points stand, going to a point or branch, and the filter. */
import React from 'react';
import { afterEach, describe, expect, it, jest } from '@jest/globals';
import { button, click, mount, settle, stubFetch, type Mounted } from 'app/testing/dom';
import type { LogTree } from './api';
import { graphOf } from './graph';
import { PartTree, saidOf } from './PartTree';

const point = (id: number, parent: number, branch: number, acts: boolean, text: string) => ({ id, parent, branch, acts, text, kind: 'applied', time: `2030-01-0${id}T12:00:00+00:00`, actor: 'user', source: 'Forge' });
const TREE: LogTree = {
  id: 'generation', label: 'Generation', here: 3,
  branches: [{ id: 1, name: 'Branch 1', start: 0, tip: 2 }, { id: 2, name: 'High', start: 1, tip: 3 }],
  points: [point(1, 0, 1, true, 'p_nom x 2'), point(2, 1, 1, false, 'p_nom +7'), point(3, 1, 2, true, 'p_nom +3')],
};
const ALL = { find: '', since: '', until: '' };
const idle = async () => {};

const fetchBefore = globalThis.fetch;
let mounted: Mounted | null = null;
afterEach(async () => { await mounted?.unmount(); mounted = null; globalThis.fetch = fetchBefore; });

describe('the graph', () => {
  it('has a lane per branch, the newest point on top and the start at the bottom', () => {
    const { rows, lines, lanes } = graphOf(TREE, ALL);
    expect(rows.map((r) => [r.id, r.lane])).toEqual([[3, 1], [2, 0], [1, 0], [0, 0]]);
    expect(lines.map((l) => [l.from.row, l.to.row, l.acts])).toEqual([[0, 2, true], [1, 2, false], [2, 3, true]]);
    expect(lanes).toBe(2);
  });

  it.each([
    ['what was applied', { ...ALL, find: '+7' }, [3, 2, 0]],
    ['the time', { ...ALL, until: '2030-01-01' }, [3, 1, 0]],
  ])('is filtered by %s; the present point stays and lines pass over hidden points', (_by, filter, ids) => {
    const { rows, lines } = graphOf(TREE, filter);
    expect(rows.map((r) => r.id)).toEqual(ids);
    expect(lines).toHaveLength(ids.length - 1);
  });
});

describe('the points of a part', () => {
  it.each([
    ['Go to point 2', { point: 2 }],
    ['Go to the start', { point: 0 }],
  ])('%s', async (label, to) => {
    const calls = stubFetch((url) => ({ json: url.includes('/go') ? { changed: 1, absent: ['p_nom of x in loads'], tree: { parts: [{ ...TREE, here: 2 }] } } : { parts: [TREE] } }));
    const reload = jest.fn(idle);
    mounted = await mount(<PartTree part="generation" label="Generation" filter={ALL} version={0} onSessionSync={idle} onSessionReload={reload} />);
    await settle();
    const root = mounted.container;
    expect(root.querySelector('[aria-current]')?.textContent).toContain('p_nom +3');
    await click(root.querySelector(`[aria-label="${label}"]`) as HTMLElement);
    await settle();
    expect(calls[1].body).toMatchObject({ places: [{ function: 'generation', ...to }] });
    expect(reload).toHaveBeenCalledTimes(1);
    expect(root.querySelector('[aria-current]')?.textContent).toContain('p_nom +7');
    expect(root.textContent).toContain('p_nom of x in loads');
    expect(button(root, 'Rename')).toBeTruthy();
  });

  it('tells what a point did', () => {
    expect(saidOf({ what: 'cell', sheet: 'generators', column: 'p_nom', name: 'gas', before: null, after: 5 })).toBe('p_nom of gas: blank, then 5');
    expect(saidOf({ what: 'series', sheet: 'loads-p_set', name: 'town', values: 3 })).toBe('loads-p_set of town: 3 values changed');
  });
});
