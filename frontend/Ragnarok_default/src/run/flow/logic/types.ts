/** Types and starter templates for Flow (graphical project process & layered scenario tree). */

export type FlowGroupKind = 'group' | 'loop';
export type FlowLoopMode = 'years' | 'convergence';
export type FlowNodeKind = 'base' | 'edit' | 'policy' | 'solve' | 'extract' | 'feedback' | 'evaluate';

export interface FlowLoopConfig {
  mode: FlowLoopMode;
  years: number[];
  metric?: string | null;
  tolerance: number;
  maxIterations: number;
}

export interface FlowGroup {
  id: string;
  name: string;
  kind: FlowGroupKind;
  collapsed: boolean;
  parentLoopId: string | null;
  loop: FlowLoopConfig | null;
}

export interface FlowSideFeed {
  fromNodeId: string;
  varName: string;
  targetParam: string;
  offset: number;
  multiplier: number;
}

export interface FlowAdjustment {
  sheet: string;
  column: string;
  carrier?: string;
  op: 'set' | 'multiply' | 'add';
  value: number | string;
}

export interface FlowFeedbackRule {
  from: string;
  to: string;
  damping: number;
  offset: number;
}

export interface FlowCheckRule {
  kind: 'optimal' | 'zero_unserved' | 'max_emissions';
  limit?: number;
}

export interface FlowNodeCacheEntry {
  inputHash?: string;
  runName?: string;
  jobId?: string;
  status: 'cached' | 'stale' | 'queued' | 'running' | 'done' | 'error';
  extracted?: unknown;
  summary?: Record<string, unknown>;
  updatedAt?: string;
  error?: string;
}

export interface FlowNode {
  id: string;
  groupId: string;
  parentId: string | null;
  order: number;
  name: string;
  kind: FlowNodeKind;
  params: Record<string, unknown>;
  sideFeeds: FlowSideFeed[];
  /** Optional user-dragged offset `{x, y}` within its group band; omitted = automatic tree layout. */
  pos?: { x: number; y: number };
  cache: Record<string, FlowNodeCacheEntry>;
}

export interface FlowDefinition {
  version: number;
  id: string;
  name: string;
  description: string;
  groups: FlowGroup[];
  nodes: FlowNode[];
}

export interface FlowPlanStep {
  nodeId: string;
  name: string;
  groupId: string;
  kind: FlowNodeKind;
  iteration: string;
  loopId: string | null;
  path: string[];
  deltas: string[];
  inputHash: string;
  status: 'cached' | 'stale';
  runName?: string | null;
}

export interface FlowPlan {
  flowId: string;
  flowName: string;
  totalSteps: number;
  cachedCount: number;
  staleCount: number;
  variables: Record<string, unknown>;
  steps: FlowPlanStep[];
}

export interface FlowPackage {
  format: 'ragnarok-flow';
  version: number;
  mode: 'template' | 'package';
  flow: FlowDefinition;
  model?: Record<string, unknown>;
}

export function createDefaultFlow(): FlowDefinition {
  return {
    version: 1,
    id: 'flow-default',
    name: 'New Flow',
    description: 'Compose Ragnarok steps into a layered scenario tree.',
    groups: [
      { id: 'grp-base', name: 'Base model', kind: 'group', collapsed: false, parentLoopId: null, loop: null },
      { id: 'grp-policy', name: 'Policy & settings', kind: 'group', collapsed: false, parentLoopId: null, loop: null },
      { id: 'grp-solve', name: 'Solve', kind: 'group', collapsed: false, parentLoopId: null, loop: null },
    ],
    nodes: [
      { id: 'n-base', groupId: 'grp-base', parentId: null, order: 0, name: 'Working model', kind: 'base', params: {}, sideFeeds: [], cache: {} },
      { id: 'n-ref', groupId: 'grp-policy', parentId: 'n-base', order: 0, name: 'Baseline', kind: 'policy', params: { carbonPrice: 0 }, sideFeeds: [], cache: {} },
      { id: 'n-solve-ref', groupId: 'grp-solve', parentId: 'n-ref', order: 0, name: 'Solve baseline', kind: 'solve', params: {}, sideFeeds: [], cache: {} },
    ],
  };
}

export function createTrackBTemplateFlow(): FlowDefinition {
  return {
    version: 1,
    id: 'flow-track-b-template',
    name: 'Cap → Common Carbon → WACC Loop',
    description: 'Extract CO₂ cap marginal price, branch investor WACC inside a yearly feedback loop, and compare social cost.',
    groups: [
      { id: 'grp-base', name: 'Base model', kind: 'group', collapsed: false, parentLoopId: null, loop: null },
      { id: 'grp-policy', name: 'Emission policy', kind: 'group', collapsed: false, parentLoopId: null, loop: null },
      {
        id: 'grp-loop',
        name: 'Yearly feedback loop',
        kind: 'loop',
        collapsed: false,
        parentLoopId: null,
        loop: { mode: 'years', years: [2027, 2030, 2035], metric: null, tolerance: 0.01, maxIterations: 5 },
      },
      { id: 'grp-wacc', name: 'Contract & WACC', kind: 'group', collapsed: false, parentLoopId: 'grp-loop', loop: null },
      { id: 'grp-solve', name: 'Solve', kind: 'group', collapsed: false, parentLoopId: 'grp-loop', loop: null },
      { id: 'grp-feedback', name: 'Feedback / Carry', kind: 'group', collapsed: false, parentLoopId: 'grp-loop', loop: null },
      { id: 'grp-eval', name: 'Social cost & checks', kind: 'group', collapsed: false, parentLoopId: null, loop: null },
    ],
    nodes: [
      { id: 'n-base', groupId: 'grp-base', parentId: null, order: 0, name: 'Base workbook', kind: 'base', params: {}, sideFeeds: [], cache: {} },
      { id: 'n-k0-cap', groupId: 'grp-policy', parentId: 'n-base', order: 0, name: 'K0 (CO₂ cap)', kind: 'policy', params: { co2Cap: 78000000, carbonPrice: 10 }, sideFeeds: [], cache: {} },
      { id: 'n-k0-cap-solve', groupId: 'grp-policy', parentId: 'n-k0-cap', order: 1, name: 'Solve K0 cap', kind: 'solve', params: {}, sideFeeds: [], cache: {} },
      { id: 'n-extract-dual', groupId: 'grp-policy', parentId: 'n-k0-cap-solve', order: 2, name: 'Extract CO₂ dual', kind: 'extract', params: { source: 'annual_budgets.dual', targetVar: 'common_carbon_price', offset: 10, multiplier: 1.0 }, sideFeeds: [], cache: {} },
      { id: 'n-common-carbon', groupId: 'grp-policy', parentId: 'n-base', order: 3, name: 'Common carbon price', kind: 'policy', params: { disableCo2Cap: true }, sideFeeds: [{ fromNodeId: 'n-extract-dual', varName: 'common_carbon_price', targetParam: 'carbonPrice', offset: 0, multiplier: 1.0 }], cache: {} },
      { id: 'n-k0', groupId: 'grp-wacc', parentId: 'n-common-carbon', order: 0, name: 'K0 (RPS 6.52%)', kind: 'edit', params: { adjustments: [{ sheet: 'generators', column: 'discount_rate', carrier: 'solar,wind', op: 'set', value: 0.0652 }] }, sideFeeds: [], cache: {} },
      { id: 'n-k3', groupId: 'grp-wacc', parentId: 'n-common-carbon', order: 1, name: 'K3 (Long-term 5.50%)', kind: 'edit', params: { adjustments: [{ sheet: 'generators', column: 'discount_rate', carrier: 'solar,wind', op: 'set', value: 0.055 }] }, sideFeeds: [], cache: {} },
      { id: 'n-solve-k0', groupId: 'grp-solve', parentId: 'n-k0', order: 0, name: 'Solve K0', kind: 'solve', params: {}, sideFeeds: [], cache: {} },
      { id: 'n-solve-k3', groupId: 'grp-solve', parentId: 'n-k3', order: 1, name: 'Solve K3', kind: 'solve', params: {}, sideFeeds: [], cache: {} },
      { id: 'n-carry-k0', groupId: 'grp-feedback', parentId: 'n-solve-k0', order: 0, name: 'Carry K0 (t → t+1)', kind: 'feedback', params: { rules: [{ from: 'p_nom_opt', to: 'p_nom', damping: 1.0, offset: 0 }] }, sideFeeds: [], cache: {} },
      { id: 'n-carry-k3', groupId: 'grp-feedback', parentId: 'n-solve-k3', order: 1, name: 'Carry K3 (t → t+1)', kind: 'feedback', params: { rules: [{ from: 'p_nom_opt', to: 'p_nom', damping: 1.0, offset: 0 }] }, sideFeeds: [], cache: {} },
      { id: 'n-eval', groupId: 'grp-eval', parentId: null, order: 0, name: 'Social cost compare', kind: 'evaluate', params: { sourceNodeIds: ['n-solve-k0', 'n-solve-k3'], socialWacc: 0.055, checks: [{ kind: 'optimal' }, { kind: 'zero_unserved' }] }, sideFeeds: [{ fromNodeId: 'n-extract-dual', varName: 'common_carbon_price', targetParam: 'carbonValuationPrice', offset: 0, multiplier: 1.0 }], cache: {} },
    ],
  };
}
