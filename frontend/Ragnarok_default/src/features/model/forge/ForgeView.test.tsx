/** Each tool of the rail shows its own panel, one at a time, whichever file draws it; a preview is still there after a look at another tool. */
import React from 'react';
import { afterEach, describe, expect, it, jest } from '@jest/globals';
import { ForgeView } from './ForgeView';
import { button, click, mount, type Mounted } from 'shared/testing/dom';

let mounted: Mounted | null = null;
afterEach(async () => { await mounted?.unmount(); mounted = null; window.localStorage.clear(); });

const model = {
  buses: [{ name: 'a', x: 1, y: 1 }, { name: 'b', x: 2, y: 1 }, { name: 'c', x: 3, y: 1 }],
  generators: [{ name: 'g', bus: 'a', carrier: 'gas', p_nom: 10.4, x: 1, y: 1 }],
  lines: [{ name: 'l', bus0: 'a', bus1: 'b', s_nom: 5 }],
};
const size = (buses: number) => ({ buses, lines: 1, transformers: 0, links: 0, generators: 1, loads: 0, storageUnits: 0 });
const reduced = { model: { buses: [{ name: 'a' }] }, busmap: { a: 'a', b: 'a', c: 'a' }, method: 'modularity', before: size(3), after: size(1) };

const show = async () => {
  mounted = await mount(
    <ForgeView model={model as never} onApplySheets={jest.fn()} onClusterPreview={async () => reduced as never} />,
  );
  return mounted.container;
};
const pick = async (root: HTMLElement, tool: string) => { await click(root.querySelector(`[data-forge-op="${tool}"]`) as HTMLElement); };
const shown = (root: HTMLElement) => Array.from(root.querySelectorAll('.forge-section h3, .view-empty p')).map((e) => e.textContent);

describe('ForgeView', () => {
  it.each([
    ['round', 'Round / Ceiling / Floor'],
    ['snap', 'Snap to nearest bus'],
    ['renewable', 'Attach renewable profiles'],
    ['cluster', 'Reduce / cluster network'],
    ['retarget', 'Retarget snapshot window'],
    ['temporalCluster', 'Temporal clustering needs a live backend session.'],
    ['sliceNetwork', 'Slicing needs a live backend session.'],
    ['mergeNetwork', 'Merging needs a live backend session.'],
    ['writeSample', 'Writing a sample needs a live backend session.'],
    ['seasonalRating', 'Seasonal line ratings need a live backend session.'],
  ])('%s shows its panel alone', async (tool, title) => {
    const root = await show();
    await pick(root, tool);
    expect(shown(root)).toEqual([title]);
  });

  it('keeps a preview while another tool is looked at', async () => {
    const root = await show();
    await pick(root, 'cluster');
    await click(button(root, 'Preview reduction') as HTMLElement);
    expect(root.textContent).toContain('Reduced 3 → 1 buses');
    await pick(root, 'round');
    expect(root.textContent).not.toContain('Reduced 3 → 1 buses');
    await pick(root, 'cluster');
    expect(root.textContent).toContain('Reduced 3 → 1 buses');
  });
});
