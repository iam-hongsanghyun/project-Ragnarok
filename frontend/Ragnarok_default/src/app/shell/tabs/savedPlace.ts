/**
 * Where an old tab opens today.
 *
 * Projects, `?view=` links and embedding hosts keep naming tabs, and the section that was open on them, from before the menu
 * followed the parts. This file is the only place that knows them. It reads and never writes: the caller stores `set`.
 */
import type { WorkspaceTab } from 'app/types';
import { LOG_PART_KEY, LOG_PARTS } from 'app/log/parts';
import { MOVED_TOOLS } from './movedTools';
import { FUNCTIONS, functionOfTab, placeOf, storageKeyOf, tabOf, tabsOf } from './registry';
import { isView, type FunctionMenu, type MenuItem } from './types';

export interface Place {
  tab: WorkspaceTab;
  /** Values to store first, so that the view opens on the right item: key and value. */
  set: [string, unknown][];
}

/** The three keys that held the open section of Settings, Market & Policy and Post-analysis, with the section they began on. */
const OLD_SECTION: Readonly<Record<string, [string, string]>> = {
  market: ['ui:market-section', 'fuelContracts'],
  postanalysis: ['ui:analysis-section', 'decisions'],
};

/** Every part had a Log page of its own before File, Log showed them all. */
const OLD_LOG_TABS = LOG_PARTS.map(({ id }) => ({ id, tab: `${id}/log` }));

/** An item that became another one: the form Hedging mix, whose rows are now offers, tariffs and risk. The page offers what the form held. */
const OLD_ITEMS: Readonly<Record<string, string>> = { procurement: 'procurementOffers' };

/** A function that went to another part, by the id it had: that was its tab, and named the key of its open item. */
const OLD_FUNCTIONS: Readonly<Record<string, string>> = { 'structure/day_ahead': 'market/day_ahead' };

export function stored(key: string): unknown {
  try { return JSON.parse(window.localStorage.getItem(key) ?? 'null'); } catch { return null; }
}

/** The place of a section or view, null for an unknown one. `fnId` picks the function when several show it. */
export function placeOfItem(id: string, fnId?: string): Place | null {
  const found = OLD_ITEMS[id] ? placeOf(OLD_ITEMS[id]) : placeOf(id, fnId);
  return found ? { tab: tabOf(found.fn, found.item), set: [[storageKeyOf(found.fn), found.item.id]] } : null;
}

/** Where a tab that was read from outside (a project, a link, a host, an agent) opens. */
export function savedPlace(tab: WorkspaceTab): Place {
  const name = tab.toLowerCase();
  if (name === 'p2x') return { tab: 'demand/p2x/composites', set: [] };
  if (name === 'screening') return { tab: 'Siting', set: [['ui:siting:view', 'screening']] };
  const log = OLD_LOG_TABS.find((l) => l.tab === name);
  if (log) return { tab: 'file/log', set: [[LOG_PART_KEY, log.id]] };
  const moved = OLD_FUNCTIONS[name];
  if (moved) return placeOfItem(String(stored(`ui:menu:${name}`)), moved) ?? placeOfFunction(moved)!;
  if (OLD_SECTION[name]) {
    const [key, first] = OLD_SECTION[name];
    return placeOfItem(String(stored(key))) ?? placeOfItem(first)!;
  }
  // These views are still there, but a part of them moved: the open part decides, and the view goes back to its first one.
  if (name === 'settings') {
    const settings = FUNCTIONS.find((f) => f.id === 'settings')!;
    const section = String(stored('ui:settings-section'));
    const place = settings.items.some((i) => i.id === section) ? null : placeOfItem(section);
    if (place) return { ...place, set: [...place.set, ['ui:settings-section', settings.items[0].id]] };
  }
  if (name === 'analysis/contracts' && stored('ui:menu:analysis/contracts') === 'procurement') {
    const place = placeOfItem('procurement')!;
    return { ...place, set: [...place.set, ['ui:menu:analysis/contracts', 'ppa']] };
  }
  if (name === 'forge') {
    const op = String(stored('ui:forge-operation'));
    const place = op in MOVED_TOOLS ? placeOfItem(`forge:${op}`) : null;
    if (place) return { ...place, set: [...place.set, ['ui:forge-operation', 'round']] };
  }
  if (name === 'history' && stored('ui:history-subtab') === 'Queue') {
    return { ...placeOfItem('queue')!, set: [...placeOfItem('queue')!.set, ['ui:history-subtab', 'History']] };
  }
  if (name === 'marketsim' && stored('ui:market:tab') === 'policies') {
    const place = placeOfItem('actorPolicies')!;
    return { ...place, set: [...place.set, ['ui:market:tab', 'run']] };
  }
  // Any case will do in a link. An external module's id is not known here and passes as typed.
  const known = ['Welcome', ...FUNCTIONS.flatMap(tabsOf)].find((t) => t.toLowerCase() === name);
  return { tab: known ?? tab, set: [] };
}

/** Where the menu entry of a function opens: the item that was open last, else its first one. `offered` leaves out the items the menus hide. */
export function placeOfFunction(id: string, offered: (fn: FunctionMenu) => readonly MenuItem[] = (f) => f.items): Place | null {
  const fn = FUNCTIONS.find((f) => f.id === id);
  if (!fn || fn.items.length === 0) return null;
  const last = stored(storageKeyOf(fn));
  const items = offered(fn).length > 0 ? offered(fn) : fn.items;
  const item = items.find((i) => i.id === last) ?? items[0];
  return { tab: tabOf(fn, item), set: last === undefined || last === null || item.id === last ? [] : [[storageKeyOf(fn), item.id]] };
}

/** The function and the item that a tab shows now. */
export function openPageOf(tab: WorkspaceTab): { fn: string; item: string } | null {
  const fn = functionOfTab(tab);
  if (!fn || fn.items.length === 0) return null;
  const last = stored(storageKeyOf(fn));
  const item = fn.items.find((i) => isView(i) && i.tab === tab) ?? fn.items.find((i) => i.id === last) ?? fn.items[0];
  return { fn: fn.id, item: item.id };
}

export const isKnownTab = (tab: WorkspaceTab): boolean => tab === 'Welcome' || functionOfTab(tab) !== undefined;
/** Tabs an embedding host may name: every built-in one, and the old ones. */
export const NAVIGABLE_TABS: readonly string[] = ['Welcome', 'Market', 'PostAnalysis', 'Screening', 'P2X', ...OLD_LOG_TABS.map((l) => l.tab), ...Object.keys(OLD_FUNCTIONS), ...FUNCTIONS.flatMap(tabsOf)];
