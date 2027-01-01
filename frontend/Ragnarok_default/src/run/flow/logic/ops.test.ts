import { expect, test } from '@jest/globals';
import { deleteNode } from './ops';
import { createDefaultFlow, FlowNode } from './types';

test('a deleted box is no longer among those that an evaluate box collects', () => {
  const flow = createDefaultFlow();
  const collect = { ...flow.nodes[2], id: 'n-all', name: 'Compare', kind: 'evaluate', params: { sourceNodeIds: ['n-solve-ref', 'n-other'] } } as FlowNode;
  const left = deleteNode({ ...flow, nodes: [...flow.nodes, collect] }, 'n-solve-ref');
  expect(left.nodes.find((n) => n.id === 'n-all')?.params.sourceNodeIds).toEqual(['n-other']);
});
