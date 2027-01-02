/** What the + of the Flow can add, the search over it, and where a new box goes. The + was pressed on a band or on a box, so the place is known but for a few cases. */
import { ABOVE } from './cases';
import { addNodeInGroup, insertGroup } from './ops';
import type { FlowDefinition, FlowGroup, FlowModule, FlowNode, FlowNodeKind } from './types';

/** Where + was pressed: a band, or a box in it. */
export interface Spot { groupId: string; nodeId?: string }

export type BoxKind = Exclude<FlowNodeKind, 'case'>;
type Added = { what: 'module'; id: string } | { what: 'box'; kind: BoxKind } | { what: 'group' | 'loop' | 'case' };
export interface Addable {
  key: string;
  label: string;
  /** Where it stands in the menus, as the heading of its part of the list. */
  place: string;
  hint?: string;
  experimental: boolean;
  /** What the search looks through. */
  words: string;
  added: Added;
}

const OWN = 'Boxes of the Flow';
const BOXES: [BoxKind, string, string][] = [
  ['base', 'Base model', 'The working model, with a part of its time if you like'],
  ['edit', 'Edit', 'Change values by sheet, column and carrier'],
  ['policy', 'Policy', 'CO₂ cap, carbon price, discount rate, constraints, run options'],
  ['solve', 'Solve', 'A solve of what stands above it'],
  ['extract', 'Extract', 'Read a value out of a result'],
  ['feedback', 'Feedback', 'Give a value to the next pass of a loop'],
  ['evaluate', 'Evaluate', 'Put results beside each other and check them'],
];
const own = (key: string, label: string, hint: string, added: Added): Addable =>
  ({ key, label, place: OWN, hint, experimental: false, words: `${OWN} ${label}`.toLowerCase(), added });

/** Everything that can be added at this spot: the boxes of the Flow, then the functions in the order of the menus. */
export function addables(flow: FlowDefinition, spot: Spot, modules: readonly FlowModule[]): Addable[] {
  const group = flow.groups.find((g) => g.id === spot.groupId);
  const box = flow.nodes.find((n) => n.id === spot.nodeId);
  const boxes = BOXES.filter(([kind]) => !box || kind !== 'base').map(([kind, label, hint]) => own(kind, label, hint, { what: 'box', kind }));
  const functions = !box || ABOVE.includes(box.kind) ? modules : []; // a case hangs under what changes the solve, not under a result
  return [
    ...(group?.module && !box ? [own('case', 'Case', `Another case of ${group.name}, that follows the project`, { what: 'case' })] : []),
    ...boxes,
    ...(box ? [] : [own('group', 'Group', 'An empty group below this one', { what: 'group' }), own('loop', 'Loop', 'A group that is passed through for each year, or until a result settles', { what: 'loop' })]),
    ...functions.map((m): Addable => ({
      key: m.id, label: m.label, place: m.place.slice(0, -1).join(' > ') || m.label, experimental: m.experimental, words: m.words, added: { what: 'module', id: m.id },
    })),
  ];
}

/** Those that have every typed word, also as a part of a word. The server does the same (`matches` in backend/run/flow/modules.py). */
export function found(all: readonly Addable[], typed: string): Addable[] {
  const parts = typed.toLowerCase().replace(/>/g, ' ').split(/\s+/).filter(Boolean);
  return all.filter((a) => parts.every((p) => a.words.includes(p)));
}

/** The boxes of these kinds in the nearest band that has any, from band `from` upwards. */
function nearest(flow: FlowDefinition, kinds: readonly string[], from: number): FlowNode[] {
  for (let i = from; i >= 0; i -= 1) {
    const there = flow.nodes.filter((n) => n.groupId === flow.groups[i].id && kinds.includes(n.kind));
    if (there.length > 0) return there;
  }
  return [];
}

/**
 * The boxes that a new one can hang under at this spot. One: it goes there. Several: the user says which. None: it hangs under nothing.
 * In a band, a change stands beside the changes there; a solve, a module and what reads a result hang under the boxes of the band.
 */
export function parentsAt(flow: FlowDefinition, spot: Spot, what: BoxKind | 'module'): FlowNode[] {
  if (spot.nodeId) return flow.nodes.filter((n) => n.id === spot.nodeId);
  const at = flow.groups.findIndex((g) => g.id === spot.groupId);
  if (what === 'base') return [];
  if (what === 'extract' || what === 'evaluate') return nearest(flow, ['solve'], at);
  if (what === 'feedback') return nearest(flow, ['solve', 'extract'], at);
  if (what === 'edit' || what === 'policy') {
    const here = new Map(flow.nodes.filter((n) => n.groupId === spot.groupId).map((n) => [n.id, n]));
    const above = new Set(Array.from(here.values()).filter((n) => ABOVE.includes(n.kind) && n.parentId && !here.has(n.parentId)).map((n) => n.parentId));
    if (above.size > 0) return flow.nodes.filter((n) => above.has(n.id));
  }
  return nearest(flow, ABOVE, at);
}

const loopAround = (group: FlowGroup): string | null => (group.kind === 'loop' ? group.id : group.parentLoopId);
const isEmpty = (flow: FlowDefinition, group: FlowGroup): boolean => group.kind === 'group' && !group.module && !flow.nodes.some((n) => n.groupId === group.id);

/** The group that a box of the Flow goes into: the band itself. The band of a module holds its cases and a loop holds groups, so there it is the group below, made where there is none. */
function groupFor(flow: FlowDefinition, groupId: string): { flow: FlowDefinition; groupId: string } {
  const at = flow.groups.findIndex((g) => g.id === groupId);
  const group = flow.groups[at];
  if (group.kind === 'group' && !group.module) return { flow, groupId };
  const next = flow.groups[at + 1];
  if (next && next.kind === 'group' && !next.module && next.parentLoopId === loopAround(group)) return { flow, groupId: next.id };
  const made = insertGroup(flow, at + 1, { parentLoopId: loopAround(group) });
  return { flow: made, groupId: made.groups[at + 1].id };
}

/** Add a box of the Flow at this spot, one under each of `parents`. */
export function addBoxAt(flow: FlowDefinition, spot: Spot, kind: BoxKind, parents: readonly (string | null)[]): { flow: FlowDefinition; node: FlowNode } {
  const place = groupFor(flow, spot.groupId);
  const label = BOXES.find(([k]) => k === kind)![1];
  let next = place.flow;
  let node: FlowNode | undefined;
  for (const parentId of parents.length > 0 ? parents : [null]) {
    let name = label;
    for (let i = 2; next.nodes.some((n) => n.name === name); i += 1) name = `${label} ${i}`;
    const added = addNodeInGroup(next, place.groupId, { parentId, kind, name });
    next = added.flow;
    node ??= added.node;
  }
  return { flow: next, node: node! };
}

/** The empty group that a module takes at this spot; in a loop one is made for it. Without one it gets a group of its own below what it hangs under. */
export function groupForModule(flow: FlowDefinition, spot: Spot): { flow: FlowDefinition; into?: string } {
  const at = flow.groups.findIndex((g) => g.id === spot.groupId);
  const group = flow.groups[at];
  if (group.kind === 'loop') {
    const next = flow.groups[at + 1];
    if (next?.parentLoopId === group.id && isEmpty(flow, next)) return { flow, into: next.id };
    const made = insertGroup(flow, at + 1, { parentLoopId: group.id });
    return { flow: made, into: made.groups[at + 1].id };
  }
  return { flow, into: isEmpty(flow, group) ? group.id : undefined };
}

/** An empty group below this band, in the same loop; a loop goes below the whole loop that the band is in. */
export function addGroupAt(flow: FlowDefinition, groupId: string, kind: 'group' | 'loop'): FlowDefinition {
  let at = flow.groups.findIndex((g) => g.id === groupId);
  const loop = loopAround(flow.groups[at]);
  if (kind === 'loop') while (loop && flow.groups[at + 1]?.parentLoopId === loop) at += 1;
  return insertGroup(flow, at + 1, kind === 'loop' ? { kind } : { parentLoopId: loop });
}

/** A Flow without groups shows one, for its + to start from. It is saved with the first thing that is added. */
export const withGroup = (flow: FlowDefinition): FlowDefinition => (flow.groups.length > 0 ? flow : insertGroup(flow, 0));
