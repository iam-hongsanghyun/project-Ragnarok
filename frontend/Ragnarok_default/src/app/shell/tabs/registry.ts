/**
 * What the menu bar shows: the `menu.tsx` of every function folder, in the order of use.
 *
 * The bar, the pages, links between views, saved tabs and the labels in the tutorials all read it. The list comes from the folders
 * (`app/register/generated.ts`), the order of the groups and parts from `parts.ts`, and the place in the part from the function itself.
 */
import type { WorkspaceTab } from 'app/types';
import { MENUS, OFFERS } from 'app/register/generated';
import { has, setSource } from 'app/register/register';
import { isView, type FunctionMenu, type MenuItem } from './types';
import { GROUPS, RIGHT_PARTS } from './parts';

setSource({ units: () => Object.keys(OFFERS), load: (unit) => (OFFERS as Record<string, Record<string, unknown>>)[unit] });

/** Where a function stands: its group, its part (what stands beside the parts comes after them), and its own place there. */
function rank(fn: FunctionMenu): number[] {
  const { group, part } = menuOf(fn);
  const g = GROUPS.findIndex((x) => x.id === group);
  if (g < 0) return [GROUPS.length + RIGHT_PARTS.findIndex((id) => id === fn.id), 0, 0];
  const { parts } = GROUPS[g];
  return [g, part ? parts.findIndex((p) => p.id === part) : parts.length, fn.order];
}

/** An item that draws with a function that is not installed goes, and so does a function that is left without one. */
function installed(fn: FunctionMenu): FunctionMenu | null {
  const items = fn.items.filter((i) => (i.needs ?? []).every(has));
  return items.length === fn.items.length ? fn : items.length > 0 ? { ...fn, items } : null;
}

export const FUNCTIONS: readonly FunctionMenu[] = MENUS
  .map((fn) => ({ fn: installed(fn), at: rank(fn) }))
  .filter((x): x is { fn: FunctionMenu; at: number[] } => x.fn !== null)
  .sort((a, b) => a.at[0] - b.at[0] || a.at[1] - b.at[1] || a.at[2] - b.at[2] || a.fn.folder.localeCompare(b.fn.folder))
  .map((x) => x.fn);

/** The tab of a function's own sections. A function that is one whole view has the tab of that view. */
export function sectionTab(fn: FunctionMenu): WorkspaceTab {
  if (fn.id === 'settings') return 'Settings';
  return fn.items.length > 0 && fn.items.every(isView) ? fn.items[0].tab : fn.id === 'plugins' ? 'plugins/modules' : fn.id;
}
export const tabOf = (fn: FunctionMenu, item: MenuItem): WorkspaceTab => (isView(item) ? item.tab : sectionTab(fn));

/** Every tab a function answers to, its first item's first. */
export const tabsOf = (fn: FunctionMenu): WorkspaceTab[] => (
  Array.from(new Set(fn.items.map((i) => tabOf(fn, i))))
);
export const functionOfTab = (tab: WorkspaceTab): FunctionMenu | undefined => FUNCTIONS.find((f) => tabsOf(f).includes(tab));

/** Where a section or view is. One that several parts show is found in the first of them, unless `fnId` names one. */
export function placeOf(id: string, fnId?: string): { fn: FunctionMenu; item: MenuItem } | undefined {
  for (const fn of fnId ? FUNCTIONS.filter((f) => f.id === fnId) : FUNCTIONS) {
    const item = fn.items.find((i) => i.id === id);
    if (item) return { fn, item };
  }
  return undefined;
}

/** The project key that holds the open item of a function. */
export const storageKeyOf = (fn: FunctionMenu): string => fn.storageKey ?? `ui:menu:${fn.id}`;

/** The place of a function in the menus, as its folder says: the group, and the part when the group has parts. A part at the right of the bar has none. */
export function menuOf(fn: FunctionMenu): { group?: string; part?: string } {
  const names = fn.folder.split('/');
  return names.length > 1 ? { group: names[0], part: names.length > 2 ? names[1] : undefined } : {};
}

/** "Market → Policy → Carbon", as the menus read; a part at the right of the bar has only its name. */
export function functionLabel(fn: FunctionMenu): string {
  const { group: groupId, part: partId } = menuOf(fn);
  const group = GROUPS.find((g) => g.id === groupId);
  const part = group?.parts.find((p) => p.id === partId);
  return [group?.label, part?.label, fn.label].filter(Boolean).join(' → ');
}
