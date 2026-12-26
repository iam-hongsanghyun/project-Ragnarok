/** Tests for Flow visual editor and directory/branch/copy-paste/move/loop operations. */
import React from 'react';
import { afterEach, beforeEach, describe, expect, it, jest } from '@jest/globals';
import { click, mount, settle, stubFetch, type Mounted } from 'app/testing/dom';
import {
  addNodeInGroup,
  copyBox,
  deleteGroup,
  insertGroup,
  moveNode,
  pasteBoxIntoTargets,
  reorderNodeInGroup,
  summarizeNodeDelta,
} from './logic/ops';
import { createDefaultFlow, createTrackBTemplateFlow } from './logic/types';
import { FlowView } from './FlowView';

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
    let f = createTrackBTemplateFlow();
    const copied = copyBox(f, 'n-k3', false)!;
    expect(copied.nodes).toHaveLength(1);

    const { flow: pasted, createdIds } = pasteBoxIntoTargets(f, copied, [
      { groupId: 'grp-wacc', parentId: 'n-k0' },
      { groupId: 'grp-wacc', parentId: 'n-k3' },
    ]);
    expect(createdIds).toHaveLength(2);
    expect(pasted.nodes.filter((n) => n.name.includes('(copy)'))).toHaveLength(2);

    // Move a box to another branch, and verify cyclic move is rejected.
    const moved = moveNode(pasted, createdIds[0], { parentId: 'n-common-carbon' });
    expect(moved.nodes.find((n) => n.id === createdIds[0])?.parentId).toBe('n-common-carbon');
    const cyclicAttempt = moveNode(moved, 'n-base', { parentId: 'n-k0' });
    expect(cyclicAttempt.nodes.find((n) => n.id === 'n-base')?.parentId).toBeNull();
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
  it('defaults to Selected-group focus mode, syncs left highlight, and switches to All-groups mode', async () => {
    window.localStorage.clear();
    m = await mount(<FlowView />);
    await settle();

    // Left shows all 3 process groups; right defaults to only the selected group ('grp-base').
    expect(document.querySelectorAll('[data-flow-group]').length).toBe(3);
    expect(document.querySelectorAll('[data-flow-band]').length).toBe(1);
    expect(document.querySelector('[data-flow-group="grp-base"]')?.classList.contains('is-active')).toBe(true);

    // Clicking a left group switches the right canvas, moves the highlight, and shows incoming/outgoing portal pills.
    await click(document.querySelector('[data-flow-group="grp-policy"]'));
    expect(document.querySelector('[data-flow-group="grp-policy"]')?.classList.contains('is-active')).toBe(true);
    expect(document.querySelector('[data-flow-band="grp-policy"]')).not.toBeNull();
    expect(document.querySelector('[data-flow-band="grp-base"]')).toBeNull();
    expect(document.querySelector('[data-flow-portal="n-base"]')?.textContent).toContain('Working model');
    expect(document.querySelector('[data-flow-portal="n-solve-ref"]')?.textContent).toContain('Solve baseline');

    // Add a branch inside the selected group -> opens inspector.
    await click(document.querySelector('[data-flow-add-branch="grp-policy"]'));
    expect(document.querySelectorAll('[data-flow-node]').length).toBe(2);
    expect(document.querySelector('.flow-inspector')).not.toBeNull();

    // Switch to All-groups mode -> all bands appear on the right.
    await click(document.querySelector('[data-flow-view-mode="all"]'));
    expect(document.querySelectorAll('[data-flow-band]').length).toBe(3);
    expect(document.querySelectorAll('[data-flow-node]').length).toBe(4);

    // Add a Loop directory from the left pane.
    await click(document.querySelector('[data-flow-add-loop]'));
    expect(document.querySelectorAll('[data-flow-group]').length).toBe(4);
    expect(document.querySelector('.flow-group-card.is-loop')).not.toBeNull();

    // Toolbar exposes Import Flow and Export Flow buttons directly.
    const buttons = Array.from(document.querySelectorAll('button')).map((b) => b.textContent?.trim());
    expect(buttons).toContain('Import Flow');
    expect(buttons).toContain('Export Flow');
  });
});
