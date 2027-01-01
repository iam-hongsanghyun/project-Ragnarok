/** Cases of a module in a Flow, as the screen needs them. What a case stores and how it is solved is decided on the server (backend/run/flow/cases.py). */
import type { FlowCase, FlowDefinition, FlowGroup, FlowNode, FlowPlan } from './types';

/** Boxes that a case can hang under: those that change what is solved. */
const ABOVE = ['base', 'edit', 'policy', 'case'];

export const moduleBox = (flow: FlowDefinition, groupId: string): FlowGroup | undefined => flow.groups.find((g) => g.id === groupId && Boolean(g.module));
export const caseOf = (flow: FlowDefinition, node: FlowNode): FlowCase | undefined =>
  moduleBox(flow, node.groupId)?.cases?.find((c) => c.id === node.params.caseId);
export const placesOf = (flow: FlowDefinition, caseId: string): FlowNode[] => flow.nodes.filter((n) => n.kind === 'case' && n.params.caseId === caseId);

/** These boxes with everything below them. */
function withBelow(flow: FlowDefinition, ids: readonly string[]): Set<string> {
  const out = new Set(ids);
  for (let more = true; more;) {
    more = false;
    for (const n of flow.nodes) if (n.parentId && out.has(n.parentId) && !out.has(n.id)) { out.add(n.id); more = true; }
  }
  return out;
}

/** The boxes that a case of this module, or a new module, can hang under. */
export function boxesAbove(flow: FlowDefinition, groupId?: string): FlowNode[] {
  const own = groupId ? withBelow(flow, flow.nodes.filter((n) => n.groupId === groupId).map((n) => n.id)) : new Set<string>();
  return flow.nodes.filter((n) => ABOVE.includes(n.kind) && !own.has(n.id));
}

/** Whether the user has to say under which box it hangs: there are several in the band it would go under. A new case (`groupId`) goes where the others hang. */
export function mustChoose(flow: FlowDefinition, groupId?: string): boolean {
  if (groupId) return new Set(flow.nodes.filter((n) => n.groupId === groupId && n.kind === 'case').map((n) => n.parentId)).size !== 1;
  const bands = flow.groups.map((g) => flow.nodes.filter((n) => n.groupId === g.id && ABOVE.includes(n.kind)).length).filter((n) => n > 0);
  return bands.length > 0 && bands[bands.length - 1] > 1;
}

/** The Flow without these boxes and all below them, for that was solved with them. A case that hangs nowhere any more goes, and so does a module without cases. */
export function withoutBranches(flow: FlowDefinition, ids: readonly string[]): { flow: FlowDefinition; removed: FlowNode[] } {
  const gone = withBelow(flow, ids);
  const nodes = flow.nodes.filter((n) => !gone.has(n.id)).map((n) => ({
    ...n,
    sideFeeds: n.sideFeeds.filter((s) => !gone.has(s.fromNodeId)),
    params: Array.isArray(n.params.sourceNodeIds) ? { ...n.params, sourceNodeIds: (n.params.sourceNodeIds as string[]).filter((i) => !gone.has(i)) } : n.params,
  }));
  const hanging = new Set(nodes.filter((n) => n.kind === 'case').map((n) => n.params.caseId));
  const groups = flow.groups.map((g) => (g.module ? { ...g, cases: (g.cases ?? []).filter((c) => hanging.has(c.id)) } : g)).filter((g) => !g.module || g.cases!.length > 0);
  return { flow: { ...flow, groups, nodes }, removed: flow.nodes.filter((n) => gone.has(n.id)) };
}

/** The name of a case is one for all the places it hangs in. */
export function renameCase(flow: FlowDefinition, groupId: string, caseId: string, name: string): FlowDefinition {
  return {
    ...flow,
    groups: flow.groups.map((g) => (g.id === groupId ? { ...g, cases: (g.cases ?? []).map((c) => (c.id === caseId ? { ...c, name } : c)) } : g)),
    nodes: flow.nodes.map((n) => (n.kind === 'case' && n.params.caseId === caseId ? { ...n, name } : n)),
  };
}

const heldBy = (flow: FlowDefinition, groupId: string) => JSON.stringify([moduleBox(flow, groupId)?.cases ?? null, flow.nodes.map((n) => n.id)]);
/** Whether the window of a case has changed something of its module. */
export const windowChanged = (opened: FlowDefinition, draft: FlowDefinition, groupId: string): boolean => heldBy(opened, groupId) !== heldBy(draft, groupId);

/**
 * What the window changed, put into the Flow as it is now: the cases of its module and the boxes it added. Everything else stays as it is now, such as the
 * results that came in while the window was open.
 */
export function savedFromWindow(now: FlowDefinition, opened: FlowDefinition, draft: FlowDefinition, groupId: string): FlowDefinition {
  const box = moduleBox(draft, groupId);
  if (!box || !moduleBox(now, groupId)) throw new Error('The module of this case was taken out of the Flow in the meantime, so there is no place to save to.');
  const had = new Set(opened.nodes.map((n) => n.id));
  const added = draft.nodes.filter((n) => !had.has(n.id));
  const there = new Set(now.groups.map((g) => g.id));
  const groups = now.groups.map((g) => (g.id === groupId ? { ...g, cases: box.cases } : g));
  for (const g of draft.groups.filter((d) => !there.has(d.id) && added.some((n) => n.groupId === d.id))) groups.push(g);
  return { ...now, groups, nodes: [...now.nodes, ...added] };
}

export interface CaseRun { caseId: string; label: string; runName: string | null; stale: boolean }
/** The solves below the cases of a module, in the order of the cases: the stored run of each, and whether its inputs have changed since. */
export function runsOfCases(flow: FlowDefinition, groupId: string, plan: FlowPlan | null): CaseRun[] {
  const byId = new Map(flow.nodes.map((n) => [n.id, n]));
  const order = (moduleBox(flow, groupId)?.cases ?? []).map((c) => c.id);
  const out: (CaseRun & { at: number })[] = [];
  for (const solve of flow.nodes.filter((n) => n.kind === 'solve')) {
    const names: string[] = [];
    let caseId = '';
    for (let n = byId.get(solve.parentId ?? ''); n; n = byId.get(n.parentId ?? '')) {
      if (n.kind !== 'case') continue;
      names.unshift(n.name);
      if (n.groupId === groupId) caseId = String(n.params.caseId);
    }
    if (!caseId) continue;
    const passes = Object.entries(solve.cache).filter(([, c]) => c.runName);
    for (const [pass, entry] of passes.length > 0 ? passes : [['default', undefined] as const]) {
      const step = plan?.steps.find((s) => s.nodeId === solve.id && s.iteration === pass);
      out.push({ caseId, at: order.indexOf(caseId), label: `${names.join(' / ')}${pass === 'default' ? '' : ` (${pass})`}`, runName: entry?.runName ?? null, stale: step ? step.status === 'stale' : false });
    }
  }
  return out.sort((a, b) => a.at - b.at).map(({ at: _at, ...run }) => run);
}

/** A typed cell as it is stored: a number as a number, an empty one as blank. */
export function cellOf(text: string): string | number | boolean | null {
  const t = text.trim();
  if (t === '') return null;
  if (t === 'true' || t === 'false') return t === 'true';
  return Number.isFinite(Number(t)) ? Number(t) : t;
}
