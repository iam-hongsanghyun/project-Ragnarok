/**
 * Pure immutable directory (left-pane) and box/branch (right-pane) operations for Flow.
 *
 * Left pane owns process groups (directories and Loop containers): rename, collapse,
 * add, insert in middle, reorder, delete (removes the whole group and its boxes).
 * Right pane owns individual boxes inside existing groups: rename, add branch/sub-step,
 * copy & paste into one or more branches, drag & drop / move, reorder within a group,
 * edit params & side-feeds, delete box.
 */
import type {
  FlowAdjustment,
  FlowDefinition,
  FlowFeedbackRule,
  FlowGroup,
  FlowGroupKind,
  FlowLoopConfig,
  FlowNode,
  FlowNodeKind,
  FlowSideFeed,
} from './types';

let idSeq = 1;
function uid(prefix: string): string {
  idSeq += 1;
  return `${prefix}-${Date.now().toString(36)}-${idSeq}`;
}

// ── Left-pane process group (directory) operations ──────────────────────────

export function insertGroup(
  flow: FlowDefinition,
  index: number,
  opts: { name?: string; kind?: FlowGroupKind; parentLoopId?: string | null } = {},
): FlowDefinition {
  const kind: FlowGroupKind = opts.kind ?? 'group';
  const group: FlowGroup = {
    id: uid(kind === 'loop' ? 'loop' : 'grp'),
    name: opts.name ?? (kind === 'loop' ? 'Yearly loop' : `Step ${flow.groups.length + 1}`),
    kind,
    collapsed: false,
    parentLoopId: kind === 'loop' ? null : (opts.parentLoopId ?? null),
    loop: kind === 'loop'
      ? { mode: 'years', years: [2027, 2030, 2035], metric: null, tolerance: 0.01, maxIterations: 5 }
      : null,
  };
  const at = Math.max(0, Math.min(index, flow.groups.length));
  const groups = [...flow.groups.slice(0, at), group, ...flow.groups.slice(at)];
  return { ...flow, groups };
}

export function renameGroup(flow: FlowDefinition, groupId: string, name: string): FlowDefinition {
  return {
    ...flow,
    groups: flow.groups.map((g) => (g.id === groupId ? { ...g, name } : g)),
  };
}

export function toggleCollapseGroup(flow: FlowDefinition, groupId: string): FlowDefinition {
  return {
    ...flow,
    groups: flow.groups.map((g) => (g.id === groupId ? { ...g, collapsed: !g.collapsed } : g)),
  };
}

export function moveGroup(flow: FlowDefinition, groupId: string, direction: -1 | 1): FlowDefinition {
  const idx = flow.groups.findIndex((g) => g.id === groupId);
  const next = idx + direction;
  if (idx < 0 || next < 0 || next >= flow.groups.length) return flow;
  const groups = [...flow.groups];
  [groups[idx], groups[next]] = [groups[next], groups[idx]];
  return { ...flow, groups };
}

export function updateGroupLoop(flow: FlowDefinition, groupId: string, patch: Partial<FlowLoopConfig>): FlowDefinition {
  return {
    ...flow,
    groups: flow.groups.map((g) => (
      g.id === groupId && g.kind === 'loop' && g.loop
        ? { ...g, loop: { ...g.loop, ...patch } }
        : g
    )),
  };
}

export function setGroupParentLoop(flow: FlowDefinition, groupId: string, parentLoopId: string | null): FlowDefinition {
  return {
    ...flow,
    groups: flow.groups.map((g) => (g.id === groupId && g.kind === 'group' ? { ...g, parentLoopId } : g)),
  };
}

/** Delete a group (directory) and every box inside it (plus child groups if it is a Loop container). */
export function deleteGroup(flow: FlowDefinition, groupId: string): FlowDefinition {
  const removedGroups = new Set<string>([groupId]);
  for (const g of flow.groups) {
    if (g.parentLoopId === groupId) removedGroups.add(g.id);
  }
  const removedNodes = new Set(flow.nodes.filter((n) => removedGroups.has(n.groupId)).map((n) => n.id));
  const parentOf = new Map(flow.nodes.map((n) => [n.id, n.parentId]));

  // Re-attach surviving downstream nodes to the nearest surviving ancestor.
  const survivingAncestor = (pid: string | null): string | null => {
    let cur = pid;
    const seen = new Set<string>();
    while (cur && removedNodes.has(cur) && !seen.has(cur)) {
      seen.add(cur);
      cur = parentOf.get(cur) ?? null;
    }
    return cur && !removedNodes.has(cur) ? cur : null;
  };

  return {
    ...flow,
    groups: flow.groups.filter((g) => !removedGroups.has(g.id)),
    nodes: flow.nodes
      .filter((n) => !removedNodes.has(n.id))
      .map((n) => ({
        ...n,
        parentId: survivingAncestor(n.parentId),
        sideFeeds: n.sideFeeds.filter((sf) => !removedNodes.has(sf.fromNodeId)),
      })),
  };
}

// ── Right-pane box & branch operations ──────────────────────────────────────

export function addNodeInGroup(
  flow: FlowDefinition,
  groupId: string,
  opts: { parentId?: string | null; name?: string; kind?: FlowNodeKind; params?: Record<string, unknown> } = {},
): { flow: FlowDefinition; node: FlowNode } {
  const inGroup = flow.nodes.filter((n) => n.groupId === groupId);
  const maxOrder = inGroup.reduce((m, n) => Math.max(m, n.order), -1);
  const kind: FlowNodeKind = opts.kind ?? 'edit';
  const node: FlowNode = {
    id: uid('n'),
    groupId,
    parentId: opts.parentId ?? null,
    order: maxOrder + 1,
    name: opts.name ?? `Branch ${inGroup.length + 1}`,
    kind,
    params: opts.params ? JSON.parse(JSON.stringify(opts.params)) : defaultParamsForKind(kind),
    sideFeeds: [],
    cache: {},
  };
  return { flow: { ...flow, nodes: [...flow.nodes, node] }, node };
}

export function defaultParamsForKind(kind: FlowNodeKind): Record<string, unknown> {
  switch (kind) {
    case 'edit':
      return { adjustments: [{ sheet: 'generators', column: 'discount_rate', carrier: '', op: 'set', value: 0.05 }] };
    case 'policy':
      return { carbonPrice: 0 };
    case 'extract':
      return { source: 'annual_budgets.dual', targetVar: 'common_carbon_price', offset: 0, multiplier: 1.0 };
    case 'feedback':
      return { rules: [{ from: 'p_nom_opt', to: 'p_nom', damping: 1.0, offset: 0 }] };
    case 'evaluate':
      return { sourceNodeIds: [], socialWacc: null, checks: [{ kind: 'optimal' }] };
    default:
      return {};
  }
}

export function renameNode(flow: FlowDefinition, nodeId: string, name: string): FlowDefinition {
  return {
    ...flow,
    nodes: flow.nodes.map((n) => (n.id === nodeId ? { ...n, name } : n)),
  };
}

export function updateNodeParams(
  flow: FlowDefinition,
  nodeId: string,
  params: Record<string, unknown>,
): FlowDefinition {
  return {
    ...flow,
    nodes: flow.nodes.map((n) => (n.id === nodeId ? { ...n, params, cache: {} } : n)),
  };
}

export function updateNodeKind(flow: FlowDefinition, nodeId: string, kind: FlowNodeKind): FlowDefinition {
  return {
    ...flow,
    nodes: flow.nodes.map((n) => (
      n.id === nodeId ? { ...n, kind, params: defaultParamsForKind(kind), cache: {} } : n
    )),
  };
}

export function updateNodeSideFeeds(
  flow: FlowDefinition,
  nodeId: string,
  sideFeeds: FlowSideFeed[],
): FlowDefinition {
  return {
    ...flow,
    nodes: flow.nodes.map((n) => (n.id === nodeId ? { ...n, sideFeeds, cache: {} } : n)),
  };
}

export const FLOW_BOX_W = 256;
export const FLOW_BOX_DEFAULT_H = 180;
export const FLOW_COL_W = 296;
export const FLOW_ROW_H = 220;
export const FLOW_ROW_GAP = 36;
export const FLOW_SNAP_GRID = 20;
export const FLOW_MAGNET_PX = 14;
export const FLOW_STAGE_PAD = 18;

/**
 * Snap a box `(x, y)` coordinate inside its group band:
 * - Strictly clamped to `x >= 0, y >= 0` so boxes stay inside their own group.
 * - Magnetically aligns within `FLOW_MAGNET_PX` to canonical column/row slots or
 *   sibling box `x`/`y` edges; otherwise snaps cleanly to the `FLOW_SNAP_GRID` (20px) grid.
 */
export function snapNodePosition(
  pos: { x: number; y: number },
  peers: ReadonlyArray<{ x: number; y: number }> = [],
): { x: number; y: number } {
  const rawX = Math.max(0, pos.x);
  const rawY = Math.max(0, pos.y);

  const snapAxis = (raw: number, slotStep: number, peerVals: number[]): number => {
    let best: number | null = null;
    let bestDist = FLOW_MAGNET_PX + 1;
    const slot = Math.max(0, Math.round(raw / slotStep) * slotStep);
    const candidates = [slot, ...peerVals];
    for (const c of candidates) {
      const d = Math.abs(raw - c);
      if (d <= FLOW_MAGNET_PX && d < bestDist) {
        best = c;
        bestDist = d;
      }
    }
    if (best !== null) return Math.max(0, Math.round(best));
    return Math.max(0, Math.round(raw / FLOW_SNAP_GRID) * FLOW_SNAP_GRID);
  };

  return {
    x: snapAxis(rawX, FLOW_COL_W, peers.map((p) => p.x)),
    y: snapAxis(rawY, FLOW_ROW_H, peers.map((p) => p.y)),
  };
}

/** Save a user-dragged `(x, y)` position for a box inside its group band with grid/slot snapping. */
export function setNodePosition(
  flow: FlowDefinition,
  nodeId: string,
  pos: { x: number; y: number },
  peers?: ReadonlyArray<{ x: number; y: number }>,
): FlowDefinition {
  const snapped = snapNodePosition(pos, peers);
  return {
    ...flow,
    nodes: flow.nodes.map((n) => (n.id === nodeId ? { ...n, pos: snapped } : n)),
  };
}

/** Clear manual positions inside one group so automatic top-to-bottom branch layout takes over. */
export function resetGroupPositions(flow: FlowDefinition, groupId: string): FlowDefinition {
  return {
    ...flow,
    nodes: flow.nodes.map((n) => {
      if (n.groupId !== groupId || !n.pos) return n;
      const copy = { ...n };
      delete copy.pos;
      return copy;
    }),
  };
}

export interface PositionedBox {
  node: FlowNode;
  x: number;
  y: number;
  col: number;
  row: number;
}

export interface BoxRect {
  x: number;
  y: number;
  w: number;
  h: number;
}

export type ConnectorAnchorMode = 'bottom-to-top' | 'top-to-bottom' | 'right-to-left' | 'left-to-right';

/**
 * Automatically pick connector anchor edges and Bézier curve based on whether
 * the target box sits vertically (above/below) or horizontally (left/right) relative to source.
 */
export function computeConnectorRoute(
  src: BoxRect,
  dst: BoxRect,
  isCrossBand = false,
): { mode: ConnectorAnchorMode; d: string; x1: number; y1: number; x2: number; y2: number; lx: number; ly: number } {
  const srcCx = src.x + src.w / 2;
  const srcCy = src.y + src.h / 2;
  const dstCx = dst.x + dst.w / 2;
  const dstCy = dst.y + dst.h / 2;
  const horizGap = dst.x - (src.x + src.w);
  const revHorizGap = src.x - (dst.x + dst.w);
  const vertGap = dst.y - (src.y + src.h);
  const revVertGap = src.y - (dst.y + dst.h);

  let mode: ConnectorAnchorMode;
  if (isCrossBand) {
    mode = dstCy >= srcCy ? 'bottom-to-top' : 'top-to-bottom';
  } else if (horizGap >= 8 && (vertGap < 8 || horizGap >= vertGap)) {
    mode = 'right-to-left';
  } else if (revHorizGap >= 8 && (vertGap < 8 || revHorizGap >= vertGap)) {
    mode = 'left-to-right';
  } else if (vertGap >= 8) {
    mode = 'bottom-to-top';
  } else if (revVertGap >= 8) {
    mode = 'top-to-bottom';
  } else if (Math.abs(dstCy - srcCy) >= Math.abs(dstCx - srcCx)) {
    mode = dstCy >= srcCy ? 'bottom-to-top' : 'top-to-bottom';
  } else {
    mode = dstCx >= srcCx ? 'right-to-left' : 'left-to-right';
  }

  let x1: number; let y1: number; let x2: number; let y2: number; let d: string;
  if (mode === 'bottom-to-top') {
    x1 = srcCx;
    y1 = src.y + src.h;
    x2 = dstCx;
    y2 = dst.y;
    const dy = Math.max(24, Math.abs(y2 - y1) * 0.45);
    d = `M ${x1} ${y1} C ${x1} ${y1 + dy}, ${x2} ${y2 - dy}, ${x2} ${y2}`;
  } else if (mode === 'top-to-bottom') {
    x1 = srcCx;
    y1 = src.y;
    x2 = dstCx;
    y2 = dst.y + dst.h;
    const dy = Math.max(24, Math.abs(y1 - y2) * 0.45);
    d = `M ${x1} ${y1} C ${x1} ${y1 - dy}, ${x2} ${y2 + dy}, ${x2} ${y2}`;
  } else if (mode === 'right-to-left') {
    x1 = src.x + src.w;
    y1 = srcCy;
    x2 = dst.x;
    y2 = dstCy;
    const dx = Math.max(28, Math.abs(x2 - x1) * 0.5);
    d = `M ${x1} ${y1} C ${x1 + dx} ${y1}, ${x2 - dx} ${y2}, ${x2} ${y2}`;
  } else {
    x1 = src.x;
    y1 = srcCy;
    x2 = dst.x + dst.w;
    y2 = dstCy;
    const dx = Math.max(28, Math.abs(x1 - x2) * 0.5);
    d = `M ${x1} ${y1} C ${x1 - dx} ${y1}, ${x2 + dx} ${y2}, ${x2} ${y2}`;
  }

  return { mode, d, x1, y1, x2, y2, lx: (x1 + x2) / 2, ly: (y1 + y2) / 2 };
}

/**
 * Automatic layout of boxes inside a single group band:
 * - Same-level sibling branches sit side-by-side horizontally (increasing `col` -> `x`).
 * - Sequential child steps inside the same group stack vertically below their parent (increasing `row` -> `y`).
 * - If a node has a user-dragged `node.pos`, that explicit `(x, y)` wins.
 */
export function layoutGroupBoxes(
  groupNodes: readonly FlowNode[],
  measuredHeights?: Readonly<Record<string, number>>,
): { boxes: PositionedBox[]; width: number; height: number } {
  const sorted = [...groupNodes].sort((a, b) => a.order - b.order || a.id.localeCompare(b.id));
  const inGroup = new Set(sorted.map((n) => n.id));
  const childrenOf = new Map<string, FlowNode[]>();
  const roots: FlowNode[] = [];

  for (const n of sorted) {
    if (n.parentId && inGroup.has(n.parentId)) {
      const list = childrenOf.get(n.parentId) ?? [];
      list.push(n);
      childrenOf.set(n.parentId, list);
    } else {
      roots.push(n);
    }
  }

  const placed: PositionedBox[] = [];
  let nextCol = 0;

  const visit = (node: FlowNode, row: number): number => {
    const kids = childrenOf.get(node.id) ?? [];
    let col: number;
    if (kids.length === 0) {
      col = nextCol;
      nextCol += 1;
    } else {
      const childCols = kids.map((k) => visit(k, row + 1));
      col = childCols[0];
    }
    placed.push({ node, col, row, x: 0, y: 0 });
    return col;
  };

  for (const r of roots) {
    visit(r, 0);
  }
  // Safety net if a disconnected cycle ever existed: place any unvisited nodes.
  const placedIds = new Set(placed.map((p) => p.node.id));
  for (const n of sorted) {
    if (!placedIds.has(n.id)) {
      const col = nextCol++;
      placed.push({ node: n, col, row: 0, x: 0, y: 0 });
    }
  }

  // Compute row Y offsets from actual measured card heights when available so tall cards never collide.
  const maxRow = placed.reduce((m, p) => Math.max(m, p.row), 0);
  const rowOffsets: number[] = [0];
  for (let r = 0; r < maxRow; r += 1) {
    const inRow = placed.filter((p) => p.row === r);
    const hasMeasured = Boolean(measuredHeights && inRow.some((p) => measuredHeights[p.node.id] != null));
    const step = hasMeasured
      ? Math.max(...inRow.map((p) => measuredHeights?.[p.node.id] ?? FLOW_BOX_DEFAULT_H)) + FLOW_ROW_GAP
      : FLOW_ROW_H;
    rowOffsets[r + 1] = rowOffsets[r] + step;
  }

  for (const p of placed) {
    p.x = p.node.pos ? p.node.pos.x : p.col * FLOW_COL_W;
    p.y = p.node.pos ? p.node.pos.y : (rowOffsets[p.row] ?? p.row * FLOW_ROW_H);
  }

  const width = placed.reduce((m, p) => Math.max(m, p.x + FLOW_BOX_W + FLOW_STAGE_PAD), FLOW_BOX_W + FLOW_STAGE_PAD);
  const height = placed.reduce((m, p) => {
    const h = measuredHeights?.[p.node.id] ?? FLOW_BOX_DEFAULT_H;
    return Math.max(m, p.y + h + FLOW_STAGE_PAD);
  }, FLOW_BOX_DEFAULT_H + FLOW_STAGE_PAD);
  return { boxes: placed, width, height };
}

/** Delete a single box; its direct children re-attach to its parent. */
export function deleteNode(flow: FlowDefinition, nodeId: string): FlowDefinition {
  const target = flow.nodes.find((n) => n.id === nodeId);
  if (!target) return flow;
  return {
    ...flow,
    nodes: flow.nodes
      .filter((n) => n.id !== nodeId)
      .map((n) => ({
        ...n,
        parentId: n.parentId === nodeId ? target.parentId : n.parentId,
        sideFeeds: n.sideFeeds.filter((sf) => sf.fromNodeId !== nodeId),
      })),
  };
}

/** Reorder a box up/down within its own group directory. */
export function reorderNodeInGroup(flow: FlowDefinition, nodeId: string, direction: -1 | 1): FlowDefinition {
  const target = flow.nodes.find((n) => n.id === nodeId);
  if (!target) return flow;
  const peers = flow.nodes
    .filter((n) => n.groupId === target.groupId)
    .sort((a, b) => a.order - b.order || a.id.localeCompare(b.id));
  const idx = peers.findIndex((n) => n.id === nodeId);
  const next = idx + direction;
  if (idx < 0 || next < 0 || next >= peers.length) return flow;
  [peers[idx], peers[next]] = [peers[next], peers[idx]];
  const orderMap = new Map(peers.map((n, i) => [n.id, i]));
  return {
    ...flow,
    nodes: flow.nodes.map((n) => (orderMap.has(n.id) ? { ...n, order: orderMap.get(n.id)! } : n)),
  };
}

function isDescendant(flow: FlowDefinition, candidateId: string, ancestorId: string): boolean {
  const byId = new Map(flow.nodes.map((n) => [n.id, n]));
  let cur: string | null = candidateId;
  const seen = new Set<string>();
  while (cur && !seen.has(cur)) {
    if (cur === ancestorId) return true;
    seen.add(cur);
    cur = byId.get(cur)?.parentId ?? null;
  }
  return false;
}

/**
 * Drag & drop / move a box to another group and/or re-attach it onto another scenario branch.
 * Refuses cyclic moves (cannot attach a node under its own descendant).
 */
export function moveNode(
  flow: FlowDefinition,
  nodeId: string,
  dest: { groupId?: string; parentId?: string | null },
): FlowDefinition {
  const node = flow.nodes.find((n) => n.id === nodeId);
  if (!node) return flow;
  const nextParent = dest.parentId === undefined ? node.parentId : dest.parentId;
  if (nextParent && (nextParent === nodeId || isDescendant(flow, nextParent, nodeId))) {
    return flow;
  }
  const nextGroup = dest.groupId ?? node.groupId;
  if (!flow.groups.some((g) => g.id === nextGroup)) return flow;
  return {
    ...flow,
    nodes: flow.nodes.map((n) => (
      n.id === nodeId ? { ...n, groupId: nextGroup, parentId: nextParent, cache: {} } : n
    )),
  };
}

export interface CopiedBox {
  /** Primary copied node (first entry) plus optional descendant nodes inside the same or lower groups. */
  nodes: FlowNode[];
}

/** Copy a single box (or its whole subtree when `includeSubtree` is true) for pasting into other branches. */
export function copyBox(flow: FlowDefinition, nodeId: string, includeSubtree = false): CopiedBox | null {
  const root = flow.nodes.find((n) => n.id === nodeId);
  if (!root) return null;
  if (!includeSubtree) {
    return { nodes: [JSON.parse(JSON.stringify(root)) as FlowNode] };
  }
  const collected: FlowNode[] = [JSON.parse(JSON.stringify(root)) as FlowNode];
  const ids = new Set<string>([root.id]);
  let grew = true;
  while (grew) {
    grew = false;
    for (const n of flow.nodes) {
      if (n.parentId && ids.has(n.parentId) && !ids.has(n.id)) {
        ids.add(n.id);
        collected.push(JSON.parse(JSON.stringify(n)) as FlowNode);
        grew = true;
      }
    }
  }
  return { nodes: collected };
}

/**
 * Paste a copied box (or subtree) into one or more target scenario branches.
 * Each target specifies `{ groupId, parentId }`.
 */
export function pasteBoxIntoTargets(
  flow: FlowDefinition,
  copied: CopiedBox,
  targets: Array<{ groupId: string; parentId: string | null }>,
): { flow: FlowDefinition; createdIds: string[] } {
  if (copied.nodes.length === 0 || targets.length === 0) return { flow, createdIds: [] };
  const added: FlowNode[] = [];
  const createdIds: string[] = [];
  const rootOrig = copied.nodes[0];

  for (const target of targets) {
    if (!flow.groups.some((g) => g.id === target.groupId)) continue;
    const idMap = new Map<string, string>();
    for (const orig of copied.nodes) {
      idMap.set(orig.id, uid('n'));
    }
    const baseOrder = flow.nodes.concat(added).filter((n) => n.groupId === target.groupId).length;
    copied.nodes.forEach((orig, idx) => {
      const newId = idMap.get(orig.id)!;
      const isRoot = orig.id === rootOrig.id;
      const nextGroup = isRoot ? target.groupId : orig.groupId;
      const nextParent = isRoot ? target.parentId : (orig.parentId ? (idMap.get(orig.parentId) ?? target.parentId) : target.parentId);
      const clone: FlowNode = {
        ...JSON.parse(JSON.stringify(orig)),
        id: newId,
        groupId: flow.groups.some((g) => g.id === nextGroup) ? nextGroup : target.groupId,
        parentId: nextParent,
        order: baseOrder + idx,
        name: isRoot ? `${orig.name} (copy)` : orig.name,
        cache: {},
      };
      added.push(clone);
      createdIds.push(newId);
    });
  }
  return { flow: { ...flow, nodes: [...flow.nodes, ...added] }, createdIds };
}

/** Short representative-value delta chips shown on each right-pane box. */
export function summarizeNodeDelta(node: FlowNode): string[] {
  const p = node.params ?? {};
  const chips: string[] = [];
  if (node.kind === 'base') {
    if (p.snapshotStart !== undefined || p.snapshotEnd !== undefined) {
      chips.push(`Snaps ${String(p.snapshotStart ?? 0)}..${String(p.snapshotEnd ?? 'end')}`);
    }
    if (p.snapshotWeight) chips.push(`Step ${String(p.snapshotWeight)}h`);
    if (chips.length === 0) chips.push('Base model');
  } else if (node.kind === 'edit') {
    const adjs = (Array.isArray(p.adjustments) ? p.adjustments : []) as FlowAdjustment[];
    for (const adj of adjs.slice(0, 3)) {
      const sym = adj.op === 'multiply' ? '×' : adj.op === 'add' ? '+' : '=';
      const carrier = adj.carrier ? ` (${adj.carrier})` : '';
      chips.push(`${adj.column}${carrier} ${sym} ${adj.value}`);
    }
  } else if (node.kind === 'policy') {
    if (p.disableCo2Cap) chips.push('CO₂ cap: off');
    if (typeof p.co2Cap === 'number') chips.push(`CO₂ cap: ${p.co2Cap.toLocaleString()} t`);
    if (typeof p.carbonPrice === 'number') chips.push(`Carbon: ${p.carbonPrice}`);
    if (typeof p.discountRate === 'number') chips.push(`Discount: ${p.discountRate}`);
    if (typeof p.customDsl === 'string' && p.customDsl.trim()) chips.push('Custom DSL');
  } else if (node.kind === 'solve') {
    chips.push('PyPSA optimise');
    if (p.dryRun) chips.push('Dry run');
  } else if (node.kind === 'extract') {
    const src = String(p.source ?? 'annual_budgets.dual');
    const target = String(p.targetVar ?? 'var');
    const off = typeof p.offset === 'number' && p.offset !== 0 ? ` + ${p.offset}` : '';
    chips.push(`${target} ← ${src}${off}`);
  } else if (node.kind === 'feedback') {
    const rules = (Array.isArray(p.rules) ? p.rules : []) as FlowFeedbackRule[];
    for (const r of rules.slice(0, 3)) {
      const damp = r.damping !== undefined && r.damping !== 1 ? ` (ψ=${r.damping})` : '';
      chips.push(`${r.from} → ${r.to}${damp}`);
    }
  } else if (node.kind === 'evaluate') {
    if (typeof p.socialWacc === 'number') chips.push(`Social WACC: ${p.socialWacc}`);
    if (typeof p.carbonValuationPrice === 'number') chips.push(`CO₂ value: ${p.carbonValuationPrice}`);
    const checks = Array.isArray(p.checks) ? p.checks : [];
    if (checks.length > 0) chips.push(`${checks.length} check(s)`);
  }
  for (const sf of node.sideFeeds ?? []) {
    chips.push(`⇠ ${sf.targetParam} ← ${sf.varName}`);
  }
  return chips.length > 0 ? chips : [node.kind];
}
