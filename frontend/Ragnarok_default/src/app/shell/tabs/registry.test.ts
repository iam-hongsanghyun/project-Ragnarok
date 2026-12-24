/**
 * Tab-module registry: the core/module boundary, and views that were renamed or moved.
 *
 * The classification is a product decision (2026-08-01): core = Welcome,
 * Build, Model, Market & Policy, Settings, Analytics, History, Plugins; every other
 * built-in tab is a module. These tests pin it so a tab can't silently change sides.
 */
import { describe, expect, it } from '@jest/globals';
import type { WorkspaceTab } from 'app/types';
import { TAB_MODULES, isTabModule, movedView } from './registry';

const MODULE_TABS: WorkspaceTab[] = ['Data', 'Forge', 'PhysicalRisk', 'Siting', 'Composites', 'ControlPanel', 'Chain', 'MarketSim', 'PostAnalysis', 'Reporting', 'Training'];
const CORE_TABS: WorkspaceTab[] = ['Welcome', 'Build', 'Model', 'Market', 'Settings', 'Analytics', 'History', 'Plugins'];

describe('the core/module split', () => {
  it('registers exactly the agreed module tabs', () => {
    expect(TAB_MODULES.map((m) => m.id).sort()).toEqual([...MODULE_TABS].sort());
  });

  it('never claims a core tab', () => {
    for (const tab of CORE_TABS) expect(isTabModule(tab)).toBe(false);
    for (const tab of MODULE_TABS) expect(isTabModule(tab)).toBe(true);
  });
});

describe('the open tab of a saved project', () => {
  it('Screening opens that part of Siting', () => {
    localStorage.clear();
    expect(movedView('Forge')).toBe('Forge');
    expect(localStorage.getItem('ui:siting:view')).toBeNull();
    expect(movedView('Screening')).toBe('Siting');
    expect(localStorage.getItem('ui:siting:view')).toBe('"screening"');
  });

  it('P2X opens Composites', () => {
    expect(movedView('P2X')).toBe('Composites');
  });
});
