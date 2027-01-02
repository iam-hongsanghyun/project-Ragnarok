/** Tests for Flow visual editor and directory/branch/copy-paste/move/loop operations. */
import React, { act } from 'react';
import { afterEach, beforeEach, describe, expect, it, jest } from '@jest/globals';
import { button, click, mount, setValue, settle, stubFetch, type Mounted } from 'app/testing/dom';
import {
  FLOW_COL_W,
  FLOW_ROW_H,
  addNodeInGroup,
  computeConnectorRoute,
  copyBox,
  deleteGroup,
  insertGroup,
  layoutGroupBoxes,
  moveNode,
  pasteBoxIntoTargets,
  reorderNodeInGroup,
  resetGroupPositions,
  setNodePosition,
  snapNodePosition,
  summarizeNodeDelta,
} from './logic/ops';
import { createDefaultFlow, type FlowDefinition } from './logic/types';
import { FlowView } from './FlowView';
import { FlowAssumptionsPanel } from './FlowAssumptionsPanel';
import type { AssumptionRow } from './logic/types';

function makeSampleBranchFlow(): FlowDefinition {
  return {
    version: 1,
    id: 'flow-sample-branch',
    name: 'Sample Branch Flow',
    description: 'Generic multi-branch Flow fixture for layout and copy/paste tests.',
    groups: [
      { id: 'grp-base', name: 'Base model', kind: 'group', collapsed: false, parentLoopId: null, loop: null },
      { id: 'grp-policy', name: 'Policy', kind: 'group', collapsed: false, parentLoopId: null, loop: null },
      { id: 'grp-wacc', name: 'Discount rate', kind: 'group', collapsed: false, parentLoopId: null, loop: null },
    ],
    nodes: [
      { id: 'n-base', groupId: 'grp-base', parentId: null, order: 0, name: 'Base workbook', kind: 'base', params: {}, sideFeeds: [], cache: {} },
      { id: 'n-cap', groupId: 'grp-policy', parentId: 'n-base', order: 0, name: 'CO₂ cap', kind: 'policy', params: { co2Cap: 1000000 }, sideFeeds: [], cache: {} },
      { id: 'n-cap-solve', groupId: 'grp-policy', parentId: 'n-cap', order: 1, name: 'Solve cap', kind: 'solve', params: {}, sideFeeds: [], cache: {} },
      { id: 'n-extract', groupId: 'grp-policy', parentId: 'n-cap-solve', order: 2, name: 'Extract dual', kind: 'extract', params: { source: 'annual_budgets.dual', targetVar: 'carbon_price', offset: 0, multiplier: 1.0 }, sideFeeds: [], cache: {} },
      { id: 'n-price', groupId: 'grp-policy', parentId: 'n-base', order: 3, name: 'Carbon price', kind: 'policy', params: { disableCo2Cap: true }, sideFeeds: [{ fromNodeId: 'n-extract', varName: 'carbon_price', targetParam: 'carbonPrice', offset: 0, multiplier: 1.0 }], cache: {} },
      { id: 'n-branch-a', groupId: 'grp-wacc', parentId: 'n-price', order: 0, name: 'Branch A', kind: 'edit', params: { adjustments: [{ sheet: 'generators', column: 'discount_rate', op: 'set', value: 0.08 }] }, sideFeeds: [], cache: {} },
      { id: 'n-branch-b', groupId: 'grp-wacc', parentId: 'n-price', order: 1, name: 'Branch B', kind: 'edit', params: { adjustments: [{ sheet: 'generators', column: 'discount_rate', op: 'set', value: 0.05 }] }, sideFeeds: [], cache: {} },
    ],
  };
}

let m: Mounted | null = null;
beforeEach(() => {
  stubFetch(() => ({
    json: {
      saved: false,
      flow: createDefaultFlow(),
      plan: { flowId: 'flow-default', flowName: 'New Flow', totalSteps: 3, cachedCount: 0, staleCount: 3, variables: {}, steps: [] },
    },
  }));
});
afterEach(async () => {
  await m?.unmount();
  m = null;
});

describe('Flow pure directory and box operations', () => {
  it('inserts and deletes directory groups, removing all boxes inside a deleted group', () => {
    let f = createDefaultFlow();
    f = insertGroup(f, 1, { name: 'Inserted middle' });
    expect(f.groups.map((g) => g.name)).toEqual(['Base model', 'Inserted middle', 'Policy & settings', 'Solve']);

    // Delete Policy & settings -> its node n-ref is removed, n-solve-ref re-attaches to n-base.
    f = deleteGroup(f, 'grp-policy');
    expect(f.groups.map((g) => g.id)).not.toContain('grp-policy');
    expect(f.nodes.map((n) => n.id)).not.toContain('n-ref');
    expect(f.nodes.find((n) => n.id === 'n-solve-ref')?.parentId).toBe('n-base');
  });

  it('supports copy & paste into multiple scenario branches and drag-drop move without cycles', () => {
    let f = makeSampleBranchFlow();
    const copied = copyBox(f, 'n-branch-b', false)!;
    expect(copied.nodes).toHaveLength(1);

    const { flow: pasted, createdIds } = pasteBoxIntoTargets(f, copied, [
      { groupId: 'grp-wacc', parentId: 'n-branch-a' },
      { groupId: 'grp-wacc', parentId: 'n-branch-b' },
    ]);
    expect(createdIds).toHaveLength(2);
    expect(pasted.nodes.filter((n) => n.name.includes('(copy)'))).toHaveLength(2);

    // Move a box to another branch, and verify cyclic move is rejected.
    const moved = moveNode(pasted, createdIds[0], { parentId: 'n-price' });
    expect(moved.nodes.find((n) => n.id === createdIds[0])?.parentId).toBe('n-price');
    const cyclicAttempt = moveNode(moved, 'n-base', { parentId: 'n-branch-a' });
    expect(cyclicAttempt.nodes.find((n) => n.id === 'n-base')?.parentId).toBeNull();
  });

  it('lays out sequential steps vertically and sibling branches horizontally, while respecting manual drag positions', () => {
    let f = makeSampleBranchFlow();
    const policyNodes = f.nodes.filter((n) => n.groupId === 'grp-policy');
    const { boxes } = layoutGroupBoxes(policyNodes);
    const byId = new Map(boxes.map((b) => [b.node.id, b]));
    // CO2 cap and Carbon price are sibling branches -> same top row (0), different columns (0 vs 1).
    expect([byId.get('n-cap')?.row, byId.get('n-cap')?.col]).toEqual([0, 0]);
    expect([byId.get('n-price')?.row, byId.get('n-price')?.col]).toEqual([0, 1]);
    // Sequential execution Cap -> Solve -> Extract stacks vertically downward in column 0.
    expect([byId.get('n-cap-solve')?.row, byId.get('n-cap-solve')?.col]).toEqual([1, 0]);
    expect([byId.get('n-extract')?.row, byId.get('n-extract')?.col]).toEqual([2, 0]);

    // Manual drag position snaps to 20px grid / magnetic column-row slots, clamps >= 0, and expands group stage bounds.
    expect(snapNodePosition({ x: -12, y: FLOW_ROW_H + 8 })).toEqual({ x: 0, y: FLOW_ROW_H });
    expect(snapNodePosition({ x: FLOW_COL_W - 6, y: 83 })).toEqual({ x: FLOW_COL_W, y: 80 });

    f = setNodePosition(f, 'n-price', { x: 423, y: 83 });
    const afterDrag = layoutGroupBoxes(f.nodes.filter((n) => n.groupId === 'grp-policy'));
    const dragged = afterDrag.boxes.find((b) => b.node.id === 'n-price');
    expect([dragged?.x, dragged?.y]).toEqual([420, 80]);
    expect(afterDrag.width).toBeGreaterThanOrEqual(420 + 256);

    f = resetGroupPositions(f, 'grp-policy');
    const reset = layoutGroupBoxes(f.nodes.filter((n) => n.groupId === 'grp-policy')).boxes.find((b) => b.node.id === 'n-price');
    expect(reset?.y).toBe(0);

    // Connector anchors adapt automatically to vertical vs horizontal relative placement,
    // and every direct connector uses 90° orthogonal routing (no cubic Bézier 'C' commands).
    const a = { x: 0, y: 0, w: 256, h: 140 };
    const vertAligned = computeConnectorRoute(a, { x: 0, y: 192, w: 256, h: 140 });
    expect(vertAligned.mode).toBe('bottom-to-top');
    expect(vertAligned.routedAroundObstacle).toBe(false);
    expect(vertAligned.d).toMatch(/^M /);
    expect(vertAligned.d).toContain(' L ');
    expect(vertAligned.d).not.toContain(' C ');

    const vertOffset = computeConnectorRoute(a, { x: 180, y: 260, w: 256, h: 140 });
    expect(vertOffset.mode).toBe('bottom-to-top');
    expect(vertOffset.routedAroundObstacle).toBe(false);
    expect(vertOffset.d).toMatch(/^M /);
    expect(vertOffset.d).toContain(' L ');
    expect(vertOffset.d).not.toContain(' C ');

    const horizAligned = computeConnectorRoute(a, { x: 296, y: 0, w: 256, h: 140 });
    expect(horizAligned.mode).toBe('right-to-left');
    expect(horizAligned.routedAroundObstacle).toBe(false);
    expect(horizAligned.d).toMatch(/^M /);
    expect(horizAligned.d).toContain(' L ');
    expect(horizAligned.d).not.toContain(' C ');

    const revHoriz = computeConnectorRoute({ x: 296, y: 0, w: 256, h: 140 }, a);
    expect(revHoriz.mode).toBe('left-to-right');
    expect(revHoriz.d).not.toContain(' C ');

    const revVert = computeConnectorRoute({ x: 0, y: 192, w: 256, h: 140 }, a);
    expect(revVert.mode).toBe('top-to-bottom');
    expect(revVert.d).not.toContain(' C ');

    // Diagonal side-feed (bottom-left -> top-right) routes right->left orthogonally through the column gutter.
    const diag = computeConnectorRoute({ x: 0, y: 384, w: 256, h: 140 }, { x: 296, y: 0, w: 256, h: 140 });
    expect(diag.mode).toBe('right-to-left');
    expect(diag.routedAroundObstacle).toBe(false);
    expect(diag.d).toMatch(/^M /);
    expect(diag.d).toContain(' L ');
    expect(diag.d).not.toContain(' C ');

    // Cross-band connector with intermediate cards directly underneath routes through the free channel instead of cutting behind them.
    const topBox = { x: 14, y: 0, w: 256, h: 140 };
    const bottomBox = { x: 14, y: 660, w: 256, h: 140 };
    const middleObstacles = [
      { x: 34, y: 200, w: 256, h: 140 },
      { x: 330, y: 200, w: 256, h: 140 },
      { x: 34, y: 420, w: 256, h: 140 },
      { x: 330, y: 420, w: 256, h: 140 },
    ];
    const avoided = computeConnectorRoute(topBox, bottomBox, { isCrossBand: true, obstacles: middleObstacles });
    expect(avoided.routedAroundObstacle).toBe(true);
    // Routes cleanly down the open channel between col 0 (..290) and col 1 (330..).
    expect(avoided.lane).toBeGreaterThan(290);
    expect(avoided.lane).toBeLessThan(330);
  });

  it('reorders boxes up/down inside a group and formats representative value deltas', () => {
    let f = createDefaultFlow();
    const { flow: f2, node: alt } = addNodeInGroup(f, 'grp-policy', { parentId: 'n-base', name: 'Carbon 50', kind: 'policy', params: { carbonPrice: 50 } });
    const reordered = reorderNodeInGroup(f2, alt.id, -1);
    const orderedIds = reordered.nodes.filter((n) => n.groupId === 'grp-policy').sort((a, b) => a.order - b.order).map((n) => n.id);
    expect(orderedIds).toEqual([alt.id, 'n-ref']);
    expect(summarizeNodeDelta(alt)).toContain('Carbon: 50');
  });
});

describe('FlowView UI', () => {
  const item = (key: string) => document.querySelector(`[data-flow-add-item="${key}"]`);
  const order = () => Array.from(document.querySelectorAll('[data-flow-band]')).map((b) => b.querySelector('.flow-band-title')!.textContent);

  it('puts each group of the rail into the row of its band, folded or not, and nothing else into the rail', async () => {
    m = await mount(<FlowView />);
    await settle();
    const rows = () => Array.from(document.querySelectorAll<HTMLElement>('[data-flow-group]')).map((cell) => {
      const band = document.querySelector<HTMLElement>(`[data-flow-band="${cell.dataset.flowGroup}"]`)!;
      expect(band.parentElement).toBe(cell.parentElement);
      expect(band.style.gridRow).toBe(cell.style.gridRow);
      return cell.style.gridRow;
    });
    expect(rows()).toEqual(['1', '2', '3']);
    await click(document.querySelector('[data-flow-group="grp-policy"] .flow-collapse-btn'));
    expect(document.querySelector('[data-flow-node="n-ref"]')).toBeNull();
    expect(rows()).toEqual(['1', '2', '3']);
    await click(document.querySelector('[data-flow-group="grp-base"] [title="A new group below this one"]'));
    expect(rows()).toEqual(['1', '2', '3', '4']);
  });

  it('adds boxes, groups and loops at the + that was pressed', async () => {
    m = await mount(<FlowView />);
    await settle();
    await click(document.querySelector('[data-flow-add="grp-policy"]'));
    expect(document.activeElement?.getAttribute('aria-label')).toBe('What to add?');
    await click(item('policy'));
    expect(document.querySelectorAll('[data-flow-band="grp-policy"] [data-flow-node]')).toHaveLength(2);
    expect(document.querySelector('.flow-inspector')).not.toBeNull();
    expect(document.querySelector('.flow-add')).toBeNull();

    await click(document.querySelector('[data-flow-add="grp-base"]'));
    await click(item('loop'));
    expect(order()).toEqual(['Base model', '↻ LoopYearly loop', 'Policy & settings', 'Solve']);
    await click(document.querySelector('[data-flow-add="n-base"]'));
    expect([item('group'), item('base')]).toEqual([null, null]); // below a box goes a box

    const buttons = Array.from(document.querySelectorAll('button')).map((b) => b.textContent?.trim());
    expect(buttons).toEqual(expect.arrayContaining(['Import Flow', 'Export Flow', 'Assumptions (0)']));
  });

  it('shows one group with its + in an empty Flow', async () => {
    stubFetch(() => ({ json: { saved: true, flow: { ...createDefaultFlow(), groups: [], nodes: [] }, plan: null } }));
    m = await mount(<FlowView />);
    await settle();
    expect(document.querySelectorAll('[data-flow-band]')).toHaveLength(1);
    await click(document.querySelector('.flow-band [data-flow-add]'));
    await click(item('base'));
    expect(document.querySelectorAll('[data-flow-node]')).toHaveLength(1);
  });

  it('asks for the stop rule of a loop and the year of an override instead of filling them in, and saves them with the Flow', async () => {
    window.localStorage.clear();
    const start = insertGroup(makeSampleBranchFlow(), 3, { kind: 'loop', name: 'Settle' });
    const loopId = start.groups[3].id;
    const saved: FlowDefinition[] = [];
    stubFetch((_url, body) => {
      if (body.flow) saved.push(body.flow as FlowDefinition);
      return { json: { saved: true, flow: start, plan: { steps: [], loops: [{ loopId, message: 'Not converged after 3 pass(es)' }] } } };
    });
    m = await mount(<FlowView />);
    await settle();
    const card = () => document.querySelector(`[data-flow-group="${loopId}"]`)!;
    const field = (label: string) => document.querySelector<HTMLInputElement>(`input[aria-label="${label}"]`);
    expect(card().textContent).toContain('Needed: years.');

    // The box of an override has a year while the Flow has a yearly loop.
    await click(document.querySelector('[data-flow-node="n-branch-a"]'));
    expect(field('Year of override 1')?.value).toBe('');
    await setValue(field('Year of override 1'), '2035');

    await setValue(card().querySelector('select'), 'convergence');
    expect(card().textContent).toContain('Needed: metric, tolerance, most passes.');
    expect(['Metric that has to settle', 'Convergence tolerance', 'Most passes'].map((l) => field(l)?.value)).toEqual(['', '', '']);
    await setValue(field('Metric that has to settle'), 'total_cost');
    await setValue(field('Convergence tolerance'), '0.2');
    await setValue(field('Most passes'), '3');
    expect(card().textContent).not.toContain('Needed');
    expect(card().textContent).toContain('Not converged after 3 pass(es)');

    await act(async () => { await new Promise((done) => { setTimeout(done, 300); }); });
    const last = saved[saved.length - 1];
    expect(last.groups[3].loop).toMatchObject({ mode: 'convergence', metric: 'total_cost', tolerance: 0.2, maxIterations: 3 });
    const branch = last.nodes.find((n) => n.id === 'n-branch-a')!;
    expect((branch.params.adjustments as Array<{ year?: number }>)[0].year).toBe(2035);
    expect(summarizeNodeDelta(branch)).toContain('discount_rate = 0.08 in 2035');
  });

  it('shows on a box which other box it waits for', async () => {
    stubFetch(() => ({
      json: {
        saved: true,
        flow: createDefaultFlow(),
        plan: {
          flowId: 'flow-default', flowName: 'New Flow', totalSteps: 3, cachedCount: 0, staleCount: 3, variables: {}, steps: [],
          waiting: [{ nodeId: 'n-ref', name: 'Baseline', iteration: 'default', waitsFor: ['Read price'] }],
        },
      },
    }));
    m = await mount(<FlowView />);
    await settle();
    expect(m.container.querySelector('[data-flow-node="n-ref"]')?.textContent).toContain('Waits for Read price');
    expect(m.container.querySelector('[data-flow-node="n-base"]')?.textContent).not.toContain('Waits for');
  });

  it('edits assumption rows in FlowAssumptionsPanel, saves, and formats assumption chips', async () => {
    const initial: AssumptionRow[] = [
      { key: 'wacc_solar', value: 0.05, unit: 'fraction', category: 'finance', source: 'IEA', notes: '' },
      { key: 'co2_price', value: 80, unit: 'EUR/t', category: 'policy', source: 'Draft', notes: '' },
      { key: 'social_wacc', value: 0.035, unit: 'fraction', category: 'finance', source: '', notes: '' },
    ];
    const onSave = jest.fn(async (_rows: AssumptionRow[]) => {});
    const onClose = jest.fn();

    m = await mount(
      <FlowAssumptionsPanel
        assumptions={initial}
        onSave={onSave}
        onClose={onClose}
      />,
    );
    await settle();

    expect(document.querySelectorAll('[data-assumption-row]').length).toBe(3);

    // Add a new row, fill key/value, save.
    await click(document.querySelector('[data-assumption-add]'));
    expect(document.querySelectorAll('[data-assumption-row]').length).toBe(4);
    const keyInput = document.querySelector<HTMLInputElement>('input[aria-label="Assumption key 4"]')!;
    const valInput = document.querySelector<HTMLInputElement>('input[aria-label="Assumption value 4"]')!;
    const nativeSetter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!;
    nativeSetter.call(keyInput, 'grid_loss');
    keyInput.dispatchEvent(new Event('input', { bubbles: true }));
    nativeSetter.call(valInput, '0.03');
    valInput.dispatchEvent(new Event('input', { bubbles: true }));
    await settle();

    await click(document.querySelector('[data-assumption-save]'));
    await settle();
    expect(onSave).toHaveBeenCalledTimes(1);
    const savedRows = onSave.mock.calls[0][0];
    expect(savedRows).toHaveLength(4);
    expect(savedRows[3].key).toBe('grid_loss');
    expect(savedRows[3].value).toBe(0.03);

    // summarizeNodeDelta displays bound assumption keys and resolved values.
    const editNode = {
      id: 'n-e',
      groupId: 'grp-base',
      parentId: null,
      order: 0,
      name: 'Edit',
      kind: 'edit' as const,
      params: { adjustments: [{ sheet: 'generators', column: 'discount_rate', op: 'set', value: 0.06, assumptionKey: 'wacc_solar' }] },
      sideFeeds: [],
      cache: {},
    };
    expect(summarizeNodeDelta(editNode, initial)).toContain('discount_rate = @wacc_solar (0.05)');
  });
});
