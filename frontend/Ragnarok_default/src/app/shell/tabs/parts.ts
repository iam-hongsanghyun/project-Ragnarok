/**
 * The groups of the menu bar in their order, and the parts of each. They are the folders of `src`: a group is a top folder, a part a folder in it, and
 * the functions are the folders below. A group without parts holds its functions directly. This file holds the order and the names of the groups and
 * parts and nothing else: each function states its entry itself, in the `menu.tsx` of its folder, with its place in the part (`registry.ts` collects them).
 */
export type GroupId = 'file' | 'model' | 'component' | 'market' | 'structure' | 'tools' | 'run' | 'results';
/** The id of a part does not name its group: saved projects and external modules hold it. A group without parts is a part itself. */
export type PartId = 'file' | 'model' | 'network' | 'generation' | 'renewables' | 'storage' | 'demand' | 'market' | 'policy' | 'structure'
  | 'tools' | 'run' | 'results' | 'analysis';

export interface PartName { id: PartId; label: string }
export const GROUPS: readonly { id: GroupId; label: string; parts: readonly PartName[] }[] = [
  { id: 'file', label: 'File', parts: [] },
  { id: 'model', label: 'Model', parts: [] },
  {
    id: 'component',
    label: 'Component',
    parts: [
      { id: 'network', label: 'Network' },
      { id: 'generation', label: 'Generation' },
      { id: 'renewables', label: 'Renewables' },
      { id: 'storage', label: 'Storage' },
      { id: 'demand', label: 'Demand' },
    ],
  },
  {
    id: 'market',
    label: 'Market',
    parts: [
      { id: 'market', label: 'Market' },
      { id: 'policy', label: 'Policy' },
    ],
  },
  { id: 'structure', label: 'Structure', parts: [] },
  { id: 'tools', label: 'Tools', parts: [] },
  { id: 'run', label: 'Run', parts: [] },
  {
    id: 'results',
    label: 'Results',
    parts: [
      { id: 'results', label: 'Results' },
      { id: 'analysis', label: 'Analysis' },
    ],
  },
];

/** The parts at the right of the bar. Each is one function, so its folder holds the `menu.tsx` directly. */
export const RIGHT_PARTS = ['training', 'plugins', 'settings'] as const;
export type RightPartId = typeof RIGHT_PARTS[number];

const PART_IDS: readonly PartId[] = GROUPS.flatMap((g) => (g.parts.length > 0 ? g.parts.map((p) => p.id) : [g.id as PartId]));
/** The areas an external module could name before the menu followed the parts. */
const OLD_AREAS: Readonly<Record<string, PartId>> = { setup: 'structure', risk: 'analysis' };

/** The part an external module's manifest names, in any case; anything else goes to Tools. */
export function partOfManifest(area: unknown): PartId {
  const name = typeof area === 'string' ? area.trim().toLowerCase() : '';
  return PART_IDS.find((id) => id === name) ?? OLD_AREAS[name] ?? 'tools';
}
