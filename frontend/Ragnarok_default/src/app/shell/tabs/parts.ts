/**
 * The parts of the menu bar, in the order a user works. They are the top folders of `src`, and the entries below a part
 * are the folders below it. This file holds the order and the names of the parts and nothing else: each function states
 * its entry itself, in the `menu.tsx` of its folder (`registry.ts` collects them).
 */
export const PARTS = [
  { id: 'model', label: 'Model' },
  { id: 'network', label: 'Network' },
  { id: 'generation', label: 'Generation' },
  { id: 'renewables', label: 'Renewables' },
  { id: 'storage', label: 'Storage' },
  { id: 'demand', label: 'Demand' },
  { id: 'market', label: 'Market' },
  { id: 'policy', label: 'Policy' },
  { id: 'structure', label: 'Structure' },
  { id: 'run', label: 'Run' },
  { id: 'results', label: 'Results' },
  { id: 'analysis', label: 'Analysis' },
  { id: 'tools', label: 'Tools' },
] as const;
export type PartId = typeof PARTS[number]['id'];

/** The parts at the right of the bar. Each is one function, so its folder holds the `menu.tsx` directly. */
export const RIGHT_PARTS = ['training', 'plugins', 'settings'] as const;
export type RightPartId = typeof RIGHT_PARTS[number];

/** The areas an external module could name before the menu followed the parts. */
const OLD_AREAS: Readonly<Record<string, PartId>> = { setup: 'structure', risk: 'analysis' };

/** The part an external module's manifest names, in any case; anything else goes to Tools. */
export function partOfManifest(area: unknown): PartId {
  const name = typeof area === 'string' ? area.trim().toLowerCase() : '';
  return PARTS.find((p) => p.id === name)?.id ?? OLD_AREAS[name] ?? 'tools';
}
