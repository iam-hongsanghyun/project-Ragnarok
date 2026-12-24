/**
 * Pointing at a view from outside the top bar, for the tour and the walkthroughs.
 *
 * The entry of a view is only on screen while the menu of its group is open. While a step points at one, the overlay names
 * it here and the menu bar holds that menu open; the ring then finds the entry like any other element.
 */
import { useEffect, useSyncExternalStore } from 'react';

const NAV = /^\[data-tour="nav-([^"]+)"\]$/;

let pointed: string | null = null;
const listeners = new Set<() => void>();

function setPointed(view: string | null) {
  if (view === pointed) return;
  pointed = view;
  listeners.forEach((l) => l());
}

const subscribe = (listener: () => void) => { listeners.add(listener); return () => { listeners.delete(listener); }; };

/** The lower-case id of the view a step points at, or null. */
export const usePointedView = (): string | null => useSyncExternalStore(subscribe, () => pointed);

/** While mounted with a `[data-tour="nav-<view>"]` selector, keep the menu that holds the view open. */
export function usePointAtView(selector: string | null | undefined) {
  const view = (selector && NAV.exec(selector)?.[1]) || null;
  useEffect(() => {
    setPointed(view);
    return () => setPointed(null);
  }, [view]);
}

/** `document.querySelector`, except that a `nav-<view>` target falls back to the group that holds the view. */
export function findTarget(selector: string): Element | null {
  const direct = document.querySelector(selector);
  if (direct) return direct;
  const view = NAV.exec(selector)?.[1];
  return view ? document.querySelector(`[data-nav-views~="${view}"]`) : null;
}
