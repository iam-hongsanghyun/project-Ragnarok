/** Types and starter templates for Flow (graphical project process & layered scenario tree). */

export type FlowGroupKind = 'group' | 'loop';
export type FlowLoopMode = 'years' | 'convergence';
export type FlowNodeKind = 'base' | 'edit' | 'policy' | 'solve' | 'extract' | 'feedback' | 'evaluate';

export interface FlowLoopConfig {
  mode: FlowLoopMode;
  years: number[];
  /** What has to settle in a convergence loop. Empty until the user states it, like the two below: a run asks for all three. */
  metric?: string | null;
  /** `value`: the metric is a change itself and has to be within the tolerance. Absent = its change from pass to pass has to. */
  measure?: 'change' | 'value';
  /** The solve boxes that decide; none = all of the loop. */
  nodeIds?: string[];
  tolerance: number | null;
  maxIterations: number | null;
}

/** How a loop stands: `message` for a convergence loop, `notes` (what each year changed in the model) for a yearly one. */
export interface FlowLoopState {
  loopId: string;
  message?: string;
  notes?: string[];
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

export interface AssumptionRow {
  key: string;
  value: number | string | boolean;
  unit: string;
  category: string;
  source: string;
  notes: string;
}

export interface FlowAssumptionsSummary {
  total: number;
}

export interface FlowAdjustment {
  sheet: string;
  column: string;
  carrier?: string;
  /** The override holds in the pass of this year alone; absent = in every pass. */
  year?: number;
  op: 'set' | 'multiply' | 'add';
  value: number | string;
  assumptionKey?: string;
}

export interface FlowFeedbackRule {
  from: string;
  to: string;
  /** Share passed on; absent = all of it. */
  damping?: number;
  offset: number;
}

export interface FlowCheckRule {
  /** '' = not chosen yet; a run asks for it. */
  kind: '' | 'optimal' | 'zero_unserved' | 'max_emissions';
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
  /** Names of the boxes whose result this one needs and that have none yet. */
  waitsFor?: string[];
  runName?: string | null;
  resolvedAssumptions?: Record<string, unknown>;
}

/** A box that a run left for later: `waitsFor` names the boxes it needs a result of. */
export interface FlowWaiting {
  nodeId: string;
  name: string;
  /** The pass of its loop, or `default`. */
  iteration: string;
  waitsFor: string[];
}

export interface FlowPlan {
  flowId: string;
  flowName: string;
  totalSteps: number;
  cachedCount: number;
  staleCount: number;
  variables: Record<string, unknown>;
  waiting?: FlowWaiting[];
  loops?: FlowLoopState[];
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
      { id: 'n-ref', groupId: 'grp-policy', parentId: 'n-base', order: 0, name: 'Baseline', kind: 'policy', params: {}, sideFeeds: [], cache: {} },
      { id: 'n-solve-ref', groupId: 'grp-solve', parentId: 'n-ref', order: 0, name: 'Solve baseline', kind: 'solve', params: {}, sideFeeds: [], cache: {} },
    ],
  };
}
