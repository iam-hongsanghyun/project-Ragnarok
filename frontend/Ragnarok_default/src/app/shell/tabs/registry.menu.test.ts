/** The menu bar is the folder tree: every function folder has one entry, and every entry has its folder. */
import { describe, expect, it, jest } from '@jest/globals';
import fs from 'fs';
import path from 'path';
import { COMPOSITES_TABS } from 'app/composites/menuItem';
import { HOME_LABEL } from 'structure/stages/market_clock/cards';
import { MOVED_TOOLS, OPERATIONS } from 'tools/forge/operations';
import { TUTORIALS } from 'training/logic/catalog';
import { pageOfTab } from '../FunctionPage';
import type { ExternalTabModule } from './external/types';
import { PARTS, partOfManifest, RIGHT_PARTS } from './parts';
import { FUNCTIONS, functionLabel, functionOfTab, placeOf, storageKeyOf, tabsOf } from './registry';
import { isKnownTab } from './savedPlace';
import { viewsOnOffer, type ViewEntry } from './viewsOnOffer';

jest.mock('app/charts/echarts/useEChart', () => ({ useEChart: () => ({ current: null }) }));

const SRC = path.resolve(process.cwd(), 'src');
const folders = (dir: string) => fs.readdirSync(path.join(SRC, dir), { withFileTypes: true }).filter((d) => d.isDirectory()).map((d) => d.name).sort();
const ids = (views: ViewEntry[]) => views.map((v) => v.id);

describe('the folders and the menu', () => {
  it('has the parts in the order of use, and a folder for each', () => {
    expect(PARTS.map((p) => p.label)).toEqual(['Model', 'Network', 'Generation', 'Renewables', 'Storage', 'Demand', 'Market', 'Policy', 'Structure', 'Run', 'Results', 'Analysis', 'Tools']);
    expect(viewsOnOffer([]).single.map((v) => v.label)).toEqual(['Training', 'Plugins', 'Settings']);
    expect(folders('.')).toEqual(['app', ...PARTS.map((p) => p.id), ...RIGHT_PARTS].sort());
  });

  it.each(PARTS.map((p) => p.id))('%s: every folder has an entry and every entry a folder', (part) => {
    const entries = FUNCTIONS.map((f) => f.id).filter((id) => id.startsWith(`${part}/`));
    expect(entries.map((id) => id.split('/')[1]).sort()).toEqual(folders(part));
    for (const id of entries) expect(fs.existsSync(path.join(SRC, id, 'menu.tsx'))).toBe(true);
  });

  it('shows every function once, with a name, a hint, an icon and something to open', () => {
    const { parts, single } = viewsOnOffer([]);
    const shown = [...parts.flatMap((p) => p.views), ...single];
    expect(ids(shown)).toEqual(FUNCTIONS.map((f) => f.id));
    expect(new Set(ids(shown)).size).toBe(shown.length);
    for (const f of FUNCTIONS) {
      expect([f.id, !!f.label, !!f.hint, !!f.icon, f.items.length > 0 || !!f.action]).toEqual([f.id, true, true, true, true]);
    }
  });

  it('shows an item once, except what several kinds of plant share', () => {
    const places = new Map<string, string[]>();
    for (const f of FUNCTIONS) for (const i of f.items) places.set(i.id, [...(places.get(i.id) ?? []), f.id]);
    const shared = Object.fromEntries(Array.from(places).filter(([, at]) => at.length > 1));
    expect(shared).toEqual({ retirement: ['generation/retirement', 'renewables/retirement', 'storage/retirement'] });
    // The composites are one view that opens under three tabs, so that the menu says from which part it was opened.
    expect(COMPOSITES_TABS.map((t) => functionOfTab(t)?.id)).toEqual(['generation/plants', 'storage/plants', 'demand/p2x']);
    // A tab opens one function, and no two functions keep their open item under one key.
    const tabs = FUNCTIONS.flatMap(tabsOf);
    expect(new Set(tabs).size).toBe(tabs.length);
    expect(new Set(FUNCTIONS.map(storageKeyOf)).size).toBe(FUNCTIONS.length);
  });

  it('keeps the tools of the Forge and the cards of the actor market at the function their list names', () => {
    for (const [tool, fn] of Object.entries(MOVED_TOOLS)) expect([tool, placeOf(`forge:${tool}`)?.fn.id]).toEqual([tool, fn]);
    expect(OPERATIONS.map((o) => o.id).filter((id) => !(id in MOVED_TOOLS))).toEqual(['round', 'adjust', 'capacityTarget']);
    for (const [id, label] of Object.entries(HOME_LABEL)) expect(functionLabel(FUNCTIONS.find((f) => f.id === id)!)).toBe(label);
  });
});

describe('external modules', () => {
  const ext = (id: string, area?: string, enabled = true): ExternalTabModule => ({ manifest: { id, label: id, area }, files: {}, enabled, installedAt: '' });
  const last = (external: ExternalTabModule[], part: string) => ids(viewsOnOffer(external).parts.find((p) => p.id === part)!.views).slice(-external.length);

  it('go to the part they name, after its own functions, and to Tools without a known one', () => {
    expect(last([ext('mine', 'results')], 'results')).toEqual(['mine']);
    expect(last([ext('a'), ext('b', 'bar'), ext('c', 'nowhere')], 'tools')).toEqual(['a', 'b', 'c']);
    expect(last([ext('off', undefined, false)], 'tools')).toEqual(['tools/master']);
  });

  it('may still name an area of the old menu', () => {
    expect([' Risk ', 'setup', 'more', undefined].map(partOfManifest)).toEqual(['analysis', 'structure', 'tools', 'tools']);
  });
});

describe('the tutorials', () => {
  const steps = TUTORIALS.flatMap((t) => t.steps);
  it('open tabs that exist', () => {
    const named = steps.flatMap((s) => [s.tab, ...(s.spotlights ?? []).map((x) => x.tab)]).filter((t): t is string => !!t);
    expect(named.filter((t) => !isKnownTab(t) || !functionOfTab(t) && t !== 'Welcome')).toEqual([]);
  });

  it('point at entries of the menu that exist', () => {
    const views = FUNCTIONS.flatMap(tabsOf).map((t) => `nav-${t.toLowerCase().replace(/\//g, '-')}`);
    const named = steps.flatMap((s) => s.spotlights ?? []).map((x) => /data-tour="(nav-[^"]+)"/.exec(x.selector)?.[1]).filter((n): n is string => !!n);
    expect(named.length).toBeGreaterThan(0);
    expect(named.filter((n) => !views.includes(n))).toEqual([]);
  });

  it('point at a section only on the page that lists it', () => {
    const stops = steps.flatMap((s) => (s.spotlights ?? []).map((x) => ({ step: s.id, tab: x.tab ?? s.tab, id: /data-settings-section="([^"]+)"/.exec(x.selector)?.[1] }))).filter((x) => x.id);
    expect(stops.length).toBeGreaterThan(0);
    expect(stops.filter((x) => !pageOfTab(x.tab)?.items.some((i) => i.id === x.id))).toEqual([]);
  });
});
