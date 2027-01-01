/**
 * What the menus leave out while the experimental functions are off (Settings > Project defaults), and where a place that is left out opens instead.
 *
 * An item is left out when the register marks it. A function, a part or a group goes only when everything in it is left out.
 */
import { experimentalEntryForItem, isExperimentalItem, type ExperimentalEntry } from 'app/project_settings/logic/experimental';
import { FUNCTIONS, functionLabel, functionOfTab, menuOf, storageKeyOf, tabOf } from './registry';
import { stored, type Place } from './savedPlace';
import { isView, type FunctionMenu, type MenuItem } from './types';

export const shownItems = (fn: FunctionMenu, showExperimental: boolean): readonly MenuItem[] => (
  showExperimental ? fn.items : fn.items.filter((i) => !isExperimentalItem(fn.id, i.id))
);
/** An entry that opens a dialog has no items and always stays. */
export const isShown = (fn: FunctionMenu, showExperimental: boolean): boolean => fn.items.length === 0 || shownItems(fn, showExperimental).length > 0;

/** A place that was asked for and is hidden. */
export interface HiddenPlace {
  entry: ExperimentalEntry;
  /** As the menus name it: "Market → Policy → Carbon → SOx, NOx and dust". */
  label: string;
  /** Where it is, to open it once the functions are on. */
  place: Place;
}

/** The item a place opens: the whole view of its tab, else the section its key names, else the first section that can be shown. */
function itemAt(fn: FunctionMenu, place: Place, showExperimental: boolean): MenuItem {
  const view = fn.items.find((i) => isView(i) && i.tab === place.tab);
  if (view) return view;
  const key = storageKeyOf(fn);
  const id = place.set.find(([k]) => k === key)?.[1] ?? stored(key);
  const sections = fn.items.filter((i) => !isView(i));
  return sections.find((i) => i.id === id) ?? shownItems(fn, showExperimental).find((i) => !isView(i)) ?? sections[0];
}

const placeIn = (fn: FunctionMenu, item: MenuItem): Place => ({ tab: tabOf(fn, item), set: [[storageKeyOf(fn), item.id]] });

/** The place itself, or for a hidden one the nearest that is shown: another item of the function, then one of the part, then of the group. */
export function land(place: Place, showExperimental: boolean): { place: Place; hidden: HiddenPlace | null } {
  const fn = functionOfTab(place.tab);
  if (showExperimental || !fn) return { place, hidden: null };
  const item = itemAt(fn, place, showExperimental);
  const entry = experimentalEntryForItem(fn.id, item.id);
  if (!entry) return { place, hidden: null };
  const { group, part } = menuOf(fn);
  const near = [
    fn,
    ...FUNCTIONS.filter((f) => menuOf(f).group === group && menuOf(f).part === part),
    ...FUNCTIONS.filter((f) => menuOf(f).group === group),
  ].find((f) => shownItems(f, showExperimental).length > 0);
  const to: Place = near ? placeIn(near, shownItems(near, showExperimental)[0]) : { tab: 'Welcome', set: [] };
  const names = [functionLabel(fn), ...(item.label === fn.label ? [] : [item.label])];
  return {
    // What else the place sets (an old key that is put back) is kept.
    place: { tab: to.tab, set: [...place.set.filter(([k]) => k !== storageKeyOf(fn)), ...to.set] },
    hidden: { entry, label: names.join(' → '), place: placeIn(fn, item) },
  };
}
