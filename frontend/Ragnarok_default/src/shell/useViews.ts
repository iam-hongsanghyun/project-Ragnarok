import { useCallback, useEffect, useMemo } from 'react';
import { storeMode } from 'features/run/chain/mode';
import type { AppSettings } from 'features/core/settings/logic/types';
import { WorkspaceTab } from 'lib/types';
import { usePersistedState } from 'shared/hooks/usePersistedState';
import { useServerChange } from 'shared/hooks/useServerChange';
import { isEmbedded, listenForShowRequests } from './embedHost';
import { groupViews } from './tabs/areas';
import { useExternalModules } from './tabs/external/useExternalModules';
import { isTabModule, parseEnabledModules, TAB_MODULES } from './tabs/registry';
import { viewsOnOffer } from './tabs/viewsOnOffer';

/** Tabs that are neither built-in modules nor external ones — always valid. */
const KNOWN_CORE_TABS: ReadonlySet<string> = new Set([
  'Welcome', 'Build', 'Model', 'Market', 'Settings', 'Analytics', 'History', 'Plugins',
]);

/**
 * Deep link: `?view=model` (any case) opens that view on load. Matches
 * a tab id case-insensitively; an unknown id yields 'Welcome' (and the bounce
 * effect in `useViews` also rejects disabled/unknown tabs). Navigation only: nothing
 * here clears or reloads the session's model.
 */
function initialTabFromUrl(): WorkspaceTab {
  const raw = new URLSearchParams(window.location.search).get('view')?.trim();
  if (!raw) return 'Welcome';
  const lower = raw.toLowerCase();
  const core = Array.from(KNOWN_CORE_TABS).find((t) => t.toLowerCase() === lower);
  if (core) return core;
  // Module tabs (Data, Forge, Siting, ...) match case-insensitively too; an
  // external module's id is not known yet at first render, so it passes through
  // as typed (the guard effect below sends an unknown id to Welcome).
  const module = TAB_MODULES.find((m) => m.id.toLowerCase() === lower);
  return module ? module.id : raw;
}

/** The open view, the views on offer and the ways to switch between them. */
export function useViews({ settings }: { settings: AppSettings }) {
  // The workspace tab is part of the project's saved state. A URL carrying
  // `?view=<tab id>` (host embedding) wins over the stored tab, see initialTabFromUrl.
  const [tab, setTab] = usePersistedState<WorkspaceTab>(
    'ui:app:tab',
    'Welcome',
    new URLSearchParams(window.location.search).get('view')?.trim() ? initialTabFromUrl() : undefined,
  );

  // ── Tab modules (Settings → Modules) ────────────────────────────────────
  // Which MODULE tabs are on offer; core tabs ignore this. Module
  // ≠ plugin — plugins live on their own (core) tab.
  const enabledModules = useMemo(
    () => parseEnabledModules(settings.enabledModules),
    [settings.enabledModules],
  );
  // External tab-modules (Settings → Modules → Add): third-party MODULES — a
  // whole tab from a user-picked directory or .zip. Distinct from plugins.
  const externalModules = useExternalModules();
  const activeExternalModule = externalModules.installed.find(
    (m) => m.enabled && m.manifest.id === tab,
  ) ?? null;
  // A disabled module's tab must be unreachable even when something navigates
  // there programmatically (a resumed walkthrough, a cross-tab link): bounce
  // to Welcome rather than render a tab the bar doesn't show. Same for an
  // external module that was removed or disabled.
  useEffect(() => {
    const knownExternal = externalModules.installed.some(
      (m) => m.enabled && m.manifest.id === tab,
    );
    // With the Chain module on, the simulation is under the switch of that tab.
    if (tab === 'MarketSim' && enabledModules.has('MarketSim') && enabledModules.has('Chain')) { storeMode('simulation'); setTab('Chain'); }
    else if (isTabModule(tab) && !enabledModules.has(tab)) setTab('Welcome');
    else if (!isTabModule(tab) && !KNOWN_CORE_TABS.has(tab) && !knownExternal) setTab('Welcome');
  }, [tab, enabledModules, externalModules.installed, setTab]);
  const viewGroups = useMemo(() => groupViews(viewsOnOffer(enabledModules, externalModules.installed)), [enabledModules, externalModules.installed]);

  // A tab module installed, enabled or removed over MCP appears in the top bar without a reload.
  useServerChange(['modules'], () => { void externalModules.refresh(); });

  // Cross-tab navigation from the Decisions launcher: the launcher lives in the
  // Post-analysis tab but some workflows (asset swap, ESS) live in Market & Policy.
  // Seed the destination tab's persisted section, then switch tab — SettingsView
  // remounts (keyed by variant) and reads the seeded section on mount.
  const handleSettingsNavigate = useCallback((section: string) => {
    const marketSections = new Set(['assetSwap', 'ess', 'carbon', 'constraints', 'constraintsAdvanced']);
    const analysisSections = new Set(['decisions', 'procurement', 'company', 'merchant', 'bidding', 'ppa']);
    const dest: WorkspaceTab = marketSections.has(section) ? 'Market' : analysisSections.has(section) ? 'PostAnalysis' : 'Settings';
    const key = dest === 'Market' ? 'ui:market-section' : dest === 'PostAnalysis' ? 'ui:analysis-section' : 'ui:settings-section';
    try { window.localStorage.setItem(key, JSON.stringify(section)); } catch { /* ignore */ }
    setTab(dest);
  }, [setTab]);
  // An embedding host (Bifrost's Ragnarok tab) asking us to show something. The
  // agent can then point at the map instead of describing where to look. The
  // listener validates origin and whitelists the tab; `select` is data the view
  // interprets, never a selector or a URL. See shell/embedHost.
  useEffect(() => {
    if (!isEmbedded()) return undefined;
    return listenForShowRequests(({ tab: dest, select, view }) => {
      if (select) {
        // Seeded the same way handleSettingsNavigate seeds a section: the
        // destination view reads it on mount rather than us reaching into it.
        try { window.localStorage.setItem('ui:embed-select', JSON.stringify(select)); } catch { /* ignore */ }
      }
      if (view && dest === 'Model') {
        try { window.localStorage.setItem('ui:model-subtab', JSON.stringify(view)); } catch { /* ignore */ }
      }
      setTab(dest);
    });
  }, [setTab]);

  return {
    tab, setTab, enabledModules, externalModules, activeExternalModule, viewGroups, handleSettingsNavigate,
  };
}

export type Views = ReturnType<typeof useViews>;
