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
  AssumptionRow,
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
      ? { mode: 'years', years: [], metric: null, tolerance: null, maxIterations: null }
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

/** The inputs a loop still needs before it can run, in the words of its fields. */
export function missingLoopInputs(loop: FlowLoopConfig): string[] {
  if (loop.mode === 'years') return loop.years.length > 0 ? [] : ['years'];
  return [
    ...(loop.metric ? [] : ['metric']),
    ...(loop.tolerance == null ? ['tolerance'] : []),
    ...(loop.maxIterations == null ? ['most passes'] : []),
  ];
}

export function setGroupParentLoop(flow: FlowDefinition, groupId: string, parentLoopId: string | null): FlowDefinition {
  return {
    ...flow,
    groups: flow.groups.map((g) => (g.id === groupId && g.kind === 'group' ? { ...g, parentLoopId } : g)),
  };
}

/** The parameters of a box without the deleted boxes among those it collects. */
function withoutCollected(params: Record<string, unknown>, gone: (id: string) => boolean): Record<string, unknown> {
  if (!Array.isArray(params?.sourceNodeIds)) return params;
  return { ...params, sourceNodeIds: (params.sourceNodeIds as string[]).filter((id) => !gone(id)) };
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
        params: withoutCollected(n.params, (id) => removedNodes.has(id)),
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
      return { adjustments: [{ sheet: '', column: '', carrier: '', op: 'set', value: '' }] };
    case 'policy':
      return {};
    case 'extract':
      return { offset: 0, multiplier: 1.0 };
    case 'feedback':
      return { rules: [{ from: '', to: '', damping: 1.0, offset: 0 }] };
    case 'evaluate':
      return { sourceNodeIds: [], checks: [] };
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
export const FLOW_COL_W = 304;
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

export interface ConnectorRouteOptions {
  isCrossBand?: boolean;
  obstacles?: readonly BoxRect[];
  srcOffset?: number;
  dstOffset?: number;
  usedVerticalLanes?: number[];
  usedHorizontalLanes?: number[];
}

export interface ConnectorRouteResult {
  mode: ConnectorAnchorMode;
  d: string;
  x1: number;
  y1: number;
  x2: number;
  y2: number;
  lx: number;
  ly: number;
  routedAroundObstacle: boolean;
  lane?: number;
}

const FLOW_ORTHO_CORNER_RADIUS = 6;

interface Pt { x: number; y: number; }

function segmentHitsBox(a: Pt, b: Pt, ob: BoxRect, pad: number): boolean {
  const minX = Math.min(a.x, b.x);
  const maxX = Math.max(a.x, b.x);
  const minY = Math.min(a.y, b.y);
  const maxY = Math.max(a.y, b.y);
  return maxX >= ob.x - pad && minX <= ob.x + ob.w + pad && maxY >= ob.y - pad && minY <= ob.y + ob.h + pad;
}

function countPolylineHits(pts: readonly Pt[], obstacles: readonly BoxRect[], pad = 6): number {
  let hits = 0;
  for (let i = 0; i < pts.length - 1; i += 1) {
    for (const ob of obstacles) {
      if (segmentHitsBox(pts[i], pts[i + 1], ob, pad)) hits += 1;
    }
  }
  return hits;
}

function polylineLength(pts: readonly Pt[]): number {
  let len = 0;
  for (let i = 0; i < pts.length - 1; i += 1) {
    len += Math.hypot(pts[i + 1].x - pts[i].x, pts[i + 1].y - pts[i].y);
  }
  return len;
}

function buildRoundedOrthoPath(rawPts: readonly Pt[], radius = 10): string {
  // Remove consecutive duplicate or collinear points.
  const pts: Pt[] = [];
  for (const p of rawPts) {
    const prev = pts[pts.length - 1];
    if (prev && Math.abs(prev.x - p.x) < 0.5 && Math.abs(prev.y - p.y) < 0.5) continue;
    pts.push(p);
  }
  const clean: Pt[] = [];
  for (let i = 0; i < pts.length; i += 1) {
    if (i > 0 && i < pts.length - 1) {
      const a = clean[clean.length - 1];
      const b = pts[i];
      const c = pts[i + 1];
      const sameX = Math.abs(a.x - b.x) < 0.5 && Math.abs(b.x - c.x) < 0.5;
      const sameY = Math.abs(a.y - b.y) < 0.5 && Math.abs(b.y - c.y) < 0.5;
      if (sameX || sameY) continue;
    }
    clean.push(pts[i]);
  }
  if (clean.length < 2) return '';
  let d = `M ${clean[0].x} ${clean[0].y}`;
  for (let i = 1; i < clean.length - 1; i += 1) {
    const prev = clean[i - 1];
    const curr = clean[i];
    const next = clean[i + 1];
    const d1 = Math.hypot(curr.x - prev.x, curr.y - prev.y);
    const d2 = Math.hypot(next.x - curr.x, next.y - curr.y);
    const cr = Math.min(radius, d1 / 2, d2 / 2);
    if (radius <= 0 || cr <= 0.1) {
      d += ` L ${curr.x} ${curr.y}`;
      continue;
    }
    const bx = curr.x - ((curr.x - prev.x) / d1) * cr;
    const by = curr.y - ((curr.y - prev.y) / d1) * cr;
    const ax = curr.x + ((next.x - curr.x) / d2) * cr;
    const ay = curr.y + ((next.y - curr.y) / d2) * cr;
    d += ` L ${bx} ${by} Q ${curr.x} ${curr.y} ${ax} ${ay}`;
  }
  const last = clean[clean.length - 1];
  d += ` L ${last.x} ${last.y}`;
  return d;
}

function mergeIntervals(intervals: Array<[number, number]>): Array<[number, number]> {
  if (intervals.length === 0) return [];
  const sorted = [...intervals].sort((a, b) => a[0] - b[0]);
  const out: Array<[number, number]> = [sorted[0]];
  for (let i = 1; i < sorted.length; i += 1) {
    const prev = out[out.length - 1];
    if (sorted[i][0] <= prev[1]) {
      prev[1] = Math.max(prev[1], sorted[i][1]);
    } else {
      out.push([sorted[i][0], sorted[i][1]]);
    }
  }
  return out;
}

function nudgeLane(base: number, used: readonly number[], minBound: number, maxBound: number): number {
  const step = 12;
  for (let k = 0; k <= 8; k += 1) {
    const offsets = k === 0 ? [0] : [k * step, -k * step];
    for (const off of offsets) {
      const c = base + off;
      if (c < minBound || c > maxBound) continue;
      if (used.every((u) => Math.abs(u - c) >= 10)) return c;
    }
  }
  return base;
}

/**
 * Pick anchor mode (`bottom-to-top`, `top-to-bottom`, `right-to-left`, `left-to-right`)
 * based on whether the target sits vertically or horizontally relative to the source.
 */
export function pickConnectorAnchorMode(src: BoxRect, dst: BoxRect, isCrossBand = false): ConnectorAnchorMode {
  const srcCx = src.x + src.w / 2;
  const srcCy = src.y + src.h / 2;
  const dstCx = dst.x + dst.w / 2;
  const dstCy = dst.y + dst.h / 2;
  const horizGap = dst.x - (src.x + src.w);
  const revHorizGap = src.x - (dst.x + dst.w);
  const vertGap = dst.y - (src.y + src.h);
  const revVertGap = src.y - (dst.y + dst.h);

  if (isCrossBand) {
    return dstCy >= srcCy ? 'bottom-to-top' : 'top-to-bottom';
  }
  if (horizGap >= 8 && (vertGap < 8 || horizGap >= vertGap)) return 'right-to-left';
  if (revHorizGap >= 8 && (vertGap < 8 || revHorizGap >= vertGap)) return 'left-to-right';
  if (vertGap >= 8) return 'bottom-to-top';
  if (revVertGap >= 8) return 'top-to-bottom';
  if (Math.abs(dstCy - srcCy) >= Math.abs(dstCx - srcCx)) {
    return dstCy >= srcCy ? 'bottom-to-top' : 'top-to-bottom';
  }
  return dstCx >= srcCx ? 'right-to-left' : 'left-to-right';
}

/**
 * Automatically pick connector anchor edges and route around any intermediate cards
 * so lines never cut behind or overlap unrelated boxes.
 */
export function computeConnectorRoute(
  src: BoxRect,
  dst: BoxRect,
  isCrossBandOrOpts: boolean | ConnectorRouteOptions = false,
): ConnectorRouteResult {
  const opts: ConnectorRouteOptions = typeof isCrossBandOrOpts === 'boolean'
    ? { isCrossBand: isCrossBandOrOpts }
    : isCrossBandOrOpts;
  const isCrossBand = Boolean(opts.isCrossBand);
  const obstacles = opts.obstacles ?? [];
  const srcOff = opts.srcOffset ?? 0;
  const dstOff = opts.dstOffset ?? 0;
  const mode = pickConnectorAnchorMode(src, dst, isCrossBand);

  const clampX = (box: BoxRect, x: number) => Math.max(box.x + 18, Math.min(box.x + box.w - 18, x));
  const clampY = (box: BoxRect, y: number) => Math.max(box.y + 18, Math.min(box.y + box.h - 18, y));

  let p0: Pt; let p3: Pt;
  let directPts: Pt[] | null = null;
  if (mode === 'bottom-to-top') {
    p0 = { x: clampX(src, src.x + src.w / 2 + srcOff), y: src.y + src.h };
    p3 = { x: clampX(dst, dst.x + dst.w / 2 + dstOff), y: dst.y };
    if (p3.y > p0.y + 8) {
      if (Math.abs(p0.x - p3.x) < 0.5) {
        directPts = [p0, p3];
      } else {
        const midY = (p0.y + p3.y) / 2;
        directPts = [p0, { x: p0.x, y: midY }, { x: p3.x, y: midY }, p3];
      }
    }
  } else if (mode === 'top-to-bottom') {
    p0 = { x: clampX(src, src.x + src.w / 2 + srcOff), y: src.y };
    p3 = { x: clampX(dst, dst.x + dst.w / 2 + dstOff), y: dst.y + dst.h };
    if (p0.y > p3.y + 8) {
      if (Math.abs(p0.x - p3.x) < 0.5) {
        directPts = [p0, p3];
      } else {
        const midY = (p0.y + p3.y) / 2;
        directPts = [p0, { x: p0.x, y: midY }, { x: p3.x, y: midY }, p3];
      }
    }
  } else if (mode === 'right-to-left') {
    p0 = { x: src.x + src.w, y: clampY(src, src.y + src.h / 2 + srcOff) };
    p3 = { x: dst.x, y: clampY(dst, dst.y + dst.h / 2 + dstOff) };
    if (p3.x > p0.x + 8) {
      if (Math.abs(p0.y - p3.y) < 0.5) {
        directPts = [p0, p3];
      } else {
        const midX = (p0.x + p3.x) / 2;
        directPts = [p0, { x: midX, y: p0.y }, { x: midX, y: p3.y }, p3];
      }
    }
  } else {
    p0 = { x: src.x, y: clampY(src, src.y + src.h / 2 + srcOff) };
    p3 = { x: dst.x + dst.w, y: clampY(dst, dst.y + dst.h / 2 + dstOff) };
    if (p0.x > p3.x + 8) {
      if (Math.abs(p0.y - p3.y) < 0.5) {
        directPts = [p0, p3];
      } else {
        const midX = (p0.x + p3.x) / 2;
        directPts = [p0, { x: midX, y: p0.y }, { x: midX, y: p3.y }, p3];
      }
    }
  }

  // Fast path: direct 90° orthogonal path hits no intermediate card.
  if (directPts && countPolylineHits(directPts, obstacles, 8) === 0) {
    return {
      mode,
      d: buildRoundedOrthoPath(directPts, FLOW_ORTHO_CORNER_RADIUS),
      x1: p0.x,
      y1: p0.y,
      x2: p3.x,
      y2: p3.y,
      lx: (p0.x + p3.x) / 2,
      ly: (p0.y + p3.y) / 2,
      routedAroundObstacle: false,
    };
  }

  // Obstacle-avoiding rounded orthogonal corridor routing.
  const pad = 8;
  if (mode === 'bottom-to-top' || mode === 'top-to-bottom') {
    const goingDown = mode === 'bottom-to-top';
    const minY = Math.min(p0.y, p3.y);
    const maxY = Math.max(p0.y, p3.y);
    const inSpan = obstacles.filter((ob) => ob.y + ob.h > minY - 4 && ob.y < maxY + 4);
    const blocked = mergeIntervals(inSpan.map((ob) => [ob.x - pad, ob.x + ob.w + pad] as [number, number]));
    const usedV = opts.usedVerticalLanes ?? [];

    const laneCandidates: Array<{ x: number; minB: number; maxB: number; cramped: boolean }> = [];
    for (let i = 0; i < blocked.length - 1; i += 1) {
      const gapL = blocked[i][1];
      const gapR = blocked[i + 1][0];
      if (gapR - gapL >= 6) {
        laneCandidates.push({ x: (gapL + gapR) / 2, minB: gapL + 2, maxB: gapR - 2, cramped: false });
      }
    }
    if (blocked.length > 0) {
      const rightX = blocked[blocked.length - 1][1] + 18;
      laneCandidates.push({ x: rightX, minB: rightX - 4, maxB: rightX + 200, cramped: false });
      const leftX = blocked[0][0] - 18;
      if (leftX >= 6) {
        laneCandidates.push({ x: leftX, minB: 6, maxB: blocked[0][0] - 4, cramped: leftX < 24 });
      }
    } else {
      laneCandidates.push({ x: Math.max(src.x + src.w, dst.x + dst.w) + 22, minB: 8, maxB: 10000, cramped: false });
    }

    // Keep exit/entry jogs strictly inside the open vertical margin outside adjacent boxes.
    let exitY = goingDown ? p0.y + 14 : p0.y - 14;
    let entryY = goingDown ? p3.y - 14 : p3.y + 14;
    for (const ob of inSpan) {
      if (goingDown) {
        if (ob.y > p0.y && ob.y < exitY + 4) exitY = (p0.y + ob.y) / 2;
        if (ob.y + ob.h < p3.y && ob.y + ob.h > entryY - 4) entryY = (p3.y + ob.y + ob.h) / 2;
      } else {
        if (ob.y + ob.h < p0.y && ob.y + ob.h > exitY - 4) exitY = (p0.y + ob.y + ob.h) / 2;
        if (ob.y > p3.y && ob.y < entryY + 4) entryY = (p3.y + ob.y) / 2;
      }
    }

    let best: { pts: Pt[]; hits: number; score: number; laneX: number } | null = null;
    for (const cand of laneCandidates) {
      const laneX = nudgeLane(cand.x, usedV, cand.minB, cand.maxB);
      const pts: Pt[] = [
        p0,
        { x: p0.x, y: exitY },
        { x: laneX, y: exitY },
        { x: laneX, y: entryY },
        { x: p3.x, y: entryY },
        p3,
      ];
      const hits = countPolylineHits(pts, obstacles, 6);
      const score = hits * 100000 + (cand.cramped ? 450 : 0) + polylineLength(pts);
      if (!best || score < best.score) {
        best = { pts, hits, score, laneX };
      }
    }
    const chosen = best!;
    if (opts.usedVerticalLanes) opts.usedVerticalLanes.push(chosen.laneX);
    return {
      mode,
      d: buildRoundedOrthoPath(chosen.pts, FLOW_ORTHO_CORNER_RADIUS),
      x1: p0.x,
      y1: p0.y,
      x2: p3.x,
      y2: p3.y,
      lx: chosen.laneX,
      ly: (exitY + entryY) / 2,
      routedAroundObstacle: true,
      lane: chosen.laneX,
    };
  }

  // Horizontal mode (`right-to-left` or `left-to-right`) hitting an obstacle in between.
  const goingRight = mode === 'right-to-left';
  const minX = Math.min(p0.x, p3.x);
  const maxX = Math.max(p0.x, p3.x);
  const inSpan = obstacles.filter((ob) => ob.x + ob.w > minX - 4 && ob.x < maxX + 4);
  const blocked = mergeIntervals(inSpan.map((ob) => [ob.y - pad, ob.y + ob.h + pad] as [number, number]));
  const usedH = opts.usedHorizontalLanes ?? [];

  const laneCandidates: Array<{ y: number; minB: number; maxB: number }> = [];
  for (let i = 0; i < blocked.length - 1; i += 1) {
    const gapT = blocked[i][1];
    const gapB = blocked[i + 1][0];
    if (gapB - gapT >= 6) {
      laneCandidates.push({ y: (gapT + gapB) / 2, minB: gapT + 2, maxB: gapB - 2 });
    }
  }
  if (blocked.length > 0) {
    const botY = blocked[blocked.length - 1][1] + 16;
    laneCandidates.push({ y: botY, minB: botY - 4, maxB: botY + 200 });
    const topY = blocked[0][0] - 16;
    if (topY >= 6) laneCandidates.push({ y: topY, minB: 6, maxB: blocked[0][0] - 4 });
  } else {
    laneCandidates.push({ y: Math.max(src.y + src.h, dst.y + dst.h) + 20, minB: 8, maxB: 10000 });
  }

  const exitX = goingRight ? p0.x + 16 : p0.x - 16;
  const entryX = goingRight ? p3.x - 16 : p3.x + 16;
  let best: { pts: Pt[]; hits: number; score: number; laneY: number } | null = null;
  for (const cand of laneCandidates) {
    const laneY = nudgeLane(cand.y, usedH, cand.minB, cand.maxB);
    const pts: Pt[] = [
      p0,
      { x: exitX, y: p0.y },
      { x: exitX, y: laneY },
      { x: entryX, y: laneY },
      { x: entryX, y: p3.y },
      p3,
    ];
    const hits = countPolylineHits(pts, obstacles, 6);
    const score = hits * 100000 + polylineLength(pts);
    if (!best || score < best.score) {
      best = { pts, hits, score, laneY };
    }
  }
  const chosen = best!;
  if (opts.usedHorizontalLanes) opts.usedHorizontalLanes.push(chosen.laneY);
  return {
    mode,
    d: buildRoundedOrthoPath(chosen.pts, FLOW_ORTHO_CORNER_RADIUS),
    x1: p0.x,
    y1: p0.y,
    x2: p3.x,
    y2: p3.y,
    lx: (exitX + entryX) / 2,
    ly: chosen.laneY,
    routedAroundObstacle: true,
    lane: chosen.laneY,
  };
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
        params: withoutCollected(n.params, (id) => id === nodeId),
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

const ASSUMPTION_EXACT_RE = /^(?:\$\{assumption:([A-Za-z0-9_.-]+)\}|@assumption:([A-Za-z0-9_.-]+))$/;

/** Short representative-value delta chips shown on each right-pane box. */
export function summarizeNodeDelta(node: FlowNode, assumptions: readonly AssumptionRow[] = []): string[] {
  const p = node.params ?? {};
  const amap = new Map(assumptions.map((r) => [r.key, r]));
  const bindings = (p.assumptionBindings && typeof p.assumptionBindings === 'object' && !Array.isArray(p.assumptionBindings))
    ? (p.assumptionBindings as Record<string, string>)
    : {};
  const fmtVal = (targetParam: string, raw: unknown): string => {
    const bkey = bindings[targetParam];
    const match = typeof raw === 'string' ? raw.trim().match(ASSUMPTION_EXACT_RE) : null;
    const rkey = bkey || (match ? (match[1] || match[2]) : null);
    if (rkey) {
      const hit = amap.get(rkey);
      return hit ? `@${rkey} (${String(hit.value)})` : `@${rkey} (missing)`;
    }
    return String(raw);
  };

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
      const valStr = adj.assumptionKey
        ? (amap.has(adj.assumptionKey) ? `@${adj.assumptionKey} (${String(amap.get(adj.assumptionKey)?.value)})` : `@${adj.assumptionKey} (missing)`)
        : fmtVal('value', adj.value);
      chips.push(`${adj.column}${carrier} ${sym} ${valStr}${adj.year == null ? '' : ` in ${adj.year}`}`);
    }
  } else if (node.kind === 'policy') {
    if (p.disableCo2Cap) chips.push('CO₂ cap: off');
    if (typeof p.co2Cap === 'number' && !bindings.co2Cap) chips.push(`CO₂ cap: ${p.co2Cap.toLocaleString()} t`);
    else if (p.co2Cap !== undefined || bindings.co2Cap) chips.push(`CO₂ cap: ${fmtVal('co2Cap', p.co2Cap)} t`);
    if (p.carbonPrice !== undefined || bindings.carbonPrice) chips.push(`Carbon: ${fmtVal('carbonPrice', p.carbonPrice)}`);
    if (p.discountRate !== undefined || bindings.discountRate) chips.push(`Discount: ${fmtVal('discountRate', p.discountRate)}`);
    if (typeof p.customDsl === 'string' && p.customDsl.trim()) chips.push('Custom DSL');
  } else if (node.kind === 'solve') {
    chips.push(p.solves ? `Solves: ${String(p.solves)}` : 'PyPSA optimise');
    if (p.dryRun) chips.push('Dry run');
    for (const [tk, ak] of Object.entries(bindings).slice(0, 2)) {
      if (ak) chips.push(`${tk}: ${fmtVal(tk, undefined)}`);
    }
  } else if (node.kind === 'extract') {
    const src = String(p.source ?? '?');
    const target = String(p.targetVar ?? '?');
    const off = typeof p.offset === 'number' && p.offset !== 0 ? ` + ${p.offset}` : '';
    chips.push(`${target} ← ${src}${off}`);
  } else if (node.kind === 'feedback') {
    const rules = (Array.isArray(p.rules) ? p.rules : []) as FlowFeedbackRule[];
    for (const r of rules.slice(0, 3)) {
      const damp = r.damping !== undefined && r.damping !== 1 ? ` (ψ=${r.damping})` : '';
      chips.push(`${r.from} → ${r.to}${damp}`);
    }
  } else if (node.kind === 'evaluate') {
    if (p.socialWacc !== undefined || bindings.socialWacc) chips.push(`Social WACC: ${fmtVal('socialWacc', p.socialWacc)}`);
    if (p.carbonValuationPrice !== undefined || bindings.carbonValuationPrice) chips.push(`CO₂ value: ${fmtVal('carbonValuationPrice', p.carbonValuationPrice)}`);
    const checks = Array.isArray(p.checks) ? p.checks : [];
    if (checks.length > 0) chips.push(`${checks.length} check(s)`);
  }
  for (const sf of node.sideFeeds ?? []) {
    chips.push(`⇠ ${sf.targetParam} ← ${sf.varName}`);
  }
  return chips.length > 0 ? chips : [node.kind];
}
