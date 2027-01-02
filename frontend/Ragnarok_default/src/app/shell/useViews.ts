import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { WorkspaceTab } from 'app/types';
import { usePersistedState } from 'app/hooks/usePersistedState';
import { useServerChange } from 'app/hooks/useServerChange';
import { APP_STATE_LIVE_EVENT } from 'app/project_settings/logic/appState';
import { isEmbedded, listenForShowRequests } from './embedHost';
import { useExternalModules } from './tabs/external/useExternalModules';
import { land, shownItems, type HiddenPlace } from './tabs/hidden';
import { isKnownTab, placeOfFunction, placeOfItem, savedPlace, type Place } from './tabs/savedPlace';
import { viewsOnOffer, type ViewEntry } from './tabs/viewsOnOffer';

/** Store what the place needs before it is drawn; a page that is open now takes it in at once. */
function store(place: Place) {
  if (place.set.length === 0) return;
  try { place.set.forEach(([key, value]) => window.localStorage.setItem(key, JSON.stringify(value))); } catch { /* the view opens on its first item */ }
  window.dispatchEvent(new CustomEvent<string[]>(APP_STATE_LIVE_EVENT, { detail: place.set.map(([key]) => key) }));
}

/** `?view=model` (any case) opens that view on load; undefined without one. Navigation only: the session's model stays. */
const tabFromUrl = (): WorkspaceTab | undefined => {
  const asked = new URLSearchParams(window.location.search);
  // `?function=<id>` opens the page of a function (the window of a case)
  const place = asked.get('function') ? placeOfFunction(asked.get('function')!) : null;
  if (place) store(place);
  return place?.tab ?? (asked.get('view')?.trim() || undefined);
};

/** The open view, the menus and the ways to switch between views. */
export function useViews(showExperimental = true) {
  // The workspace tab is part of the project's saved state. A URL carrying
  // `?view=<tab id>` (host embedding) wins over the stored tab.
  const [tab, setStoredTab] = usePersistedState<WorkspaceTab>('ui:app:tab', 'Welcome', tabFromUrl());
  /** The tab this screen itself opened last. Any other value came from outside and may be an old one. */
  const opened = useRef<WorkspaceTab | null>(null);
  /** A ref: the ways to open a view stay the same functions when the switch changes, so nothing that holds one acts again. */
  const show = useRef(showExperimental);
  show.current = showExperimental;
  /** The hidden place that was asked for last, until another view is opened. */
  const [hiddenPlace, setHiddenPlace] = useState<HiddenPlace | null>(null);
  const goTo = useCallback((asked: Place | null, all = show.current) => {
    if (!asked) return;
    const { place, hidden } = land(asked, all);
    setHiddenPlace(hidden);
    store(place);
    opened.current = place.tab;
    setStoredTab(place.tab);
  }, [setStoredTab]);
  const setTab = useCallback((next: WorkspaceTab) => goTo({ tab: next, set: [] }), [goTo]);

  // External tab-modules (Plugins → External modules): third-party MODULES — a
  // whole tab from a user-picked directory or .zip. Distinct from plugins.
  const externalModules = useExternalModules();
  const activeExternalModule = externalModules.installed.find(
    (m) => m.enabled && m.manifest.id === tab,
  ) ?? null;
  useEffect(() => {
    const fromOutside = opened.current !== tab;
    // Also when the switch goes off while a place that it hides is open.
    const { place, hidden } = land(fromOutside ? savedPlace(tab) : { tab, set: [] }, showExperimental);
    if (fromOutside || hidden) {
      setHiddenPlace(hidden);
      store(place);
      opened.current = place.tab;
      if (place.tab !== tab) { setStoredTab(place.tab); return; }
    }
    // The tab of an external module that was removed or switched off must be unreachable
    // even when something navigates there: go to Welcome rather than render a tab the bar
    // doesn't show.
    const knownExternal = externalModules.installed.some(
      (m) => m.enabled && m.manifest.id === tab,
    );
    if (!isKnownTab(tab) && !knownExternal) setTab('Welcome');
  }, [tab, externalModules.installed, setTab, setStoredTab, showExperimental]);
  useEffect(() => { if (showExperimental) setHiddenPlace(null); }, [showExperimental]);
  const viewGroups = useMemo(
    () => viewsOnOffer(externalModules.installed, { showExperimental }),
    [externalModules.installed, showExperimental],
  );

  // A tab module installed, enabled or removed over MCP appears in the top bar without a reload.
  useServerChange(['modules'], () => { void externalModules.refresh(); });

  /** Open a section or view wherever it is; `fnId` when several functions show it. */
  const openItem = useCallback((id: string, fnId?: string) => goTo(placeOfItem(id, fnId)), [goTo]);
  /** Open a menu entry: the item of the function that was open last. An external module opens under its own id. */
  const openEntry = useCallback((entry: ViewEntry) => goTo(placeOfFunction(entry.id, (f) => shownItems(f, show.current)) ?? { tab: entry.tabs[0], set: [] }), [goTo]);

  /** Open a function of the menu by its id. */
  const openFunction = useCallback((id: string) => goTo(placeOfFunction(id, (f) => shownItems(f, show.current))), [goTo]);
  /** Open the hidden place after all; the caller turns the switch on with it. */
  const openHidden = useCallback(() => { if (hiddenPlace) goTo(hiddenPlace.place, true); }, [hiddenPlace, goTo]);
  const closeHidden = useCallback(() => setHiddenPlace(null), []);
  // An embedding host (Bifrost's Ragnarok tab) asking us to show something. The
  // agent can then point at the map instead of describing where to look. The
  // listener validates origin and whitelists the tab; `select` is data the view
  // interprets, never a selector or a URL. See app/shell/embedHost.
  useEffect(() => {
    if (!isEmbedded()) return undefined;
    return listenForShowRequests(({ tab: dest, select, view }) => {
      if (select) {
        // Seeded the same way `store` seeds a section: the
        // destination view reads it on mount rather than us reaching into it.
        try { window.localStorage.setItem('ui:embed-select', JSON.stringify(select)); } catch { /* ignore */ }
      }
      if (view && dest === 'Model') {
        try { window.localStorage.setItem('ui:model-subtab', JSON.stringify(view)); } catch { /* ignore */ }
      }
      goTo(savedPlace(dest));
    });
  }, [goTo]);

  return {
    tab, setTab, openItem, openFunction, openEntry, externalModules, activeExternalModule, viewGroups, showExperimental, hiddenPlace, openHidden, closeHidden,
    /** The open tab is hidden, and the effect above goes to a shown one. */
    leaving: !showExperimental && land({ tab, set: [] }, false).hidden !== null,
  };
}

export type Views = ReturnType<typeof useViews>;
