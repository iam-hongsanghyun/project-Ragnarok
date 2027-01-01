/** The menu bar is the folder tree, on three levels: group, part, function. Every function folder has one entry, and every entry has its folder. */
import { describe, expect, it, jest } from '@jest/globals';
import fs from 'fs';
import path from 'path';
import { COMPOSITES_TABS } from 'app/composites/menuItem';
import { expansionPlaces } from 'app/expansion/places';
import { marketCards } from 'app/market_cards/cards';
import { OPERATIONS } from 'tools/forge/operations';
import { MOVED_TOOLS } from './movedTools';
import { TUTORIALS } from 'training/logic/catalog';
import { pageOfTab } from '../FunctionPage';
import type { ExternalTabModule } from './external/types';
import { GROUPS, partOfManifest, RIGHT_PARTS } from './parts';
import { FUNCTIONS, functionLabel, functionOfTab, placeOf, storageKeyOf, tabsOf } from './registry';
import { isKnownTab } from './savedPlace';
import { viewsOf, viewsOnOffer, type ViewEntry } from './viewsOnOffer';

jest.mock('app/charts/echarts/useEChart', () => ({ useEChart: () => ({ current: null }) }));

const SRC = path.resolve(process.cwd(), 'src');
const folders = (dir: string) => fs.readdirSync(path.join(SRC, dir), { withFileTypes: true }).filter((d) => d.isDirectory()).map((d) => d.name).sort();
const below = (dir: string): string[] => fs.readdirSync(path.join(SRC, dir), { withFileTypes: true }).flatMap((d) => (d.isDirectory() ? below(`${dir}${d.name}/`) : [`${dir}${d.name}`]));
const ids = (views: ViewEntry[]) => views.map((v) => v.id);

describe('the folders and the menu', () => {
  const { groups, single } = viewsOnOffer([]);

  it('has the groups and their parts in order, and a folder for each', () => {
    expect(GROUPS.map((g) => [g.label, ...g.parts.map((p) => p.label)])).toEqual([
      ['File'], ['Model'], ['Component', 'Network', 'Generation', 'Renewables', 'Storage', 'Demand'], ['Market', 'Market', 'Policy'],
      ['Structure'], ['Tools'], ['Run'], ['Results', 'Results', 'Analysis'],
    ]);
    expect(single.map((v) => v.label)).toEqual(['Training', 'Plugins', 'Settings']);
    expect(folders('.')).toEqual(['app', ...GROUPS.map((g) => g.id), ...RIGHT_PARTS].sort());
  });

  it('is the same on all three levels: group, part and function', () => {
    /** What the menus open, as folders. */
    const shown: string[] = [...single.map((v) => v.id)];
    const folderOf = (id: string) => FUNCTIONS.find((f) => f.id === id)!.folder;
    for (const g of groups) {
      for (const part of g.parts) {
        for (const v of part.views) {
          expect(folderOf(v.id)).toBe(`${g.id}/${part.id}/${folderOf(v.id).split('/').pop()}`);
          shown.push(folderOf(v.id));
        }
      }
      for (const v of g.views) {
        expect(folderOf(v.id)).toBe(`${g.id}/${folderOf(v.id).split('/').pop()}`);
        shown.push(folderOf(v.id));
      }
      // Below a group: its parts, and the functions that stand in it directly. Below a part: its functions.
      expect([g.id, folders(g.id)]).toEqual([g.id, [...g.parts.map((p) => p.id), ...g.views.map((v) => folderOf(v.id).split('/')[1])].sort()]);
      for (const part of g.parts) expect([part.id, folders(`${g.id}/${part.id}`)]).toEqual([part.id, part.views.map((v) => folderOf(v.id).split('/')[2]).sort()]);
    }
    const onDisk = below('').filter((f) => f.endsWith('/menu.tsx')).map((f) => f.replace(/\/menu\.tsx$/, ''));
    expect(shown.sort()).toEqual(onDisk.sort());
    // The menu a folder holds is the one that names it.
    for (const f of FUNCTIONS) expect(fs.readFileSync(path.join(SRC, f.folder, 'menu.tsx'), 'utf8')).toMatch(new RegExp(`id: '${f.id}',\\s+folder: '${f.folder}',`));
  });

  it('opens the functions of File, Model, Structure, Tools and Run directly, and the composites of every kind below the parts of Component', () => {
    const named = Object.fromEntries(groups.map((g) => [g.id, g.views.map((v) => v.label)]));
    expect(named).toEqual({
      file: ['Files', 'Log'], model: ['Build', 'Check', 'Editor', 'Time'], component: ['All composites'], market: ['Procurement'],
      structure: ['Horizon', 'Stages'],
      tools: ['Data', 'Forge', 'Master model'], run: ['Queue', 'Scenarios', 'Flow'], results: [],
    });
  });

  it('keeps the id of a function, which saved projects hold, when its folder moves', () => {
    const last = (at: string) => at.split('/').pop();
    for (const f of FUNCTIONS) expect(last(f.id)).toBe(last(f.folder));
    const old = FUNCTIONS.filter((f) => f.id !== f.folder && !f.folder.endsWith(`/${f.id}`)).map((f) => f.id);
    expect(old).toEqual(['model/files', 'model/composites']);
    expect(storageKeyOf(FUNCTIONS.find((f) => f.folder === 'market/policy/carbon')!)).toBe('ui:menu:policy/carbon');
  });

  it('shows every function once, with a name, a hint, an icon and something to open', () => {
    const shown = [...groups.flatMap(viewsOf), ...single];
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
    // The composites of every kind, and those of each part.
    expect(COMPOSITES_TABS.map((t) => functionOfTab(t)?.id)).toEqual(['model/composites', 'generation/plants', 'storage/plants', 'demand/p2x']);
    // A tab opens one function, and no two functions keep their open item under one key.
    const tabs = FUNCTIONS.flatMap(tabsOf);
    expect(new Set(tabs).size).toBe(tabs.length);
    expect(new Set(FUNCTIONS.map(storageKeyOf)).size).toBe(FUNCTIONS.length);
  });

  it('draws a section, a card of the actor market and a table that edits the project in one place only', () => {
    const files = below('').filter((f) => /\.tsx?$/.test(f) && !/\.test\./.test(f));
    const code = new Map(files.map((f) => [f, fs.readFileSync(path.join(SRC, f), 'utf8')]));
    const named = (of: RegExp, file: string) => Array.from((code.get(file) ?? '').matchAll(of)).map((m) => m[1]);
    /** The file a component comes from in `file`; its own one when it is defined there. Two components may have one name. */
    const source = (name: string, file: string) => {
      const from = new RegExp(`import (?:type )?\\{[^}]*\\b${name}\\b[^}]*\\} from '([^']+)'`).exec(code.get(file)!)?.[1];
      return !from ? file.replace(/\.tsx?$/, '') : from.startsWith('.') ? path.posix.join(path.posix.dirname(file), from) : from;
    };
    const drawn = files.flatMap((f) => named(/(?:<|\bCard: )([A-Z]\w+)\b/g, f).map((name) => ({ at: f, what: `${source(name, f)}#${name}` })));
    const sections = files.filter((f) => f.endsWith('/menu.tsx')).flatMap((f) => named(/<([A-Z]\w+) \{\.\.\.p\}/g, f).map((name) => `${source(name, f)}#${name}`));
    const cards = files.filter((f) => f.endsWith('/offers.ts')).flatMap((f) => named(/\bCard: ([A-Z]\w+)(?= \})/g, f).map((name) => `${source(name, f)}#${name}`));
    expect(sections.length).toBeGreaterThan(0);
    expect(cards.length).toBeGreaterThan(0);
    const tables = ['app/expansion/CarrierGrowthEditor#CarrierGrowthEditor', 'market/market/companies/build_limits/CapacityLimitsCard#CapacityLimitsCard'];
    const twice = [...sections, ...cards, ...tables].map((what) => [what, Array.from(new Set(drawn.filter((d) => d.what === what).map((d) => d.at)))] as const).filter(([, at]) => at.length !== 1);
    expect(twice).toEqual([]);
  });

  it('keeps the tools of the Forge and the cards of the actor market at the function their list names', () => {
    for (const [tool, fn] of Object.entries(MOVED_TOOLS)) expect([tool, placeOf(`forge:${tool}`)?.fn.id]).toEqual([tool, fn]);
    expect(OPERATIONS.map((o) => o.id).filter((id) => !(id in MOVED_TOOLS))).toEqual(['round', 'adjust', 'capacityTarget']);
    for (const { fn, item, label } of expansionPlaces()) expect([functionLabel(FUNCTIONS.find((f) => f.id === fn)!), placeOf(item)?.fn.id]).toEqual([label, fn]);
    expect(marketCards().length).toBeGreaterThan(0);
    expect(new Set(marketCards().map((c) => c.order)).size).toBe(marketCards().length);
    for (const { home } of marketCards()) if (home) expect(FUNCTIONS.map((f) => f.id)).toContain(home);
  });
});

describe('external modules', () => {
  const ext = (id: string, area?: string, enabled = true): ExternalTabModule => ({ manifest: { id, label: id, area }, files: {}, enabled, installedAt: '' });
  const last = (external: ExternalTabModule[], part: string) => {
    const { groups } = viewsOnOffer(external);
    return ids((groups.flatMap((g) => g.parts).find((p) => p.id === part) ?? groups.find((g) => g.id === part)!).views).slice(-external.length);
  };

  it('go to the part they name, after its own functions, and to Tools without a known one', () => {
    expect(last([ext('mine', 'results')], 'results')).toEqual(['mine']);
    for (const part of ['model', 'network', 'generation', 'renewables', 'storage', 'demand', 'market', 'policy', 'structure', 'run', 'analysis', 'tools']) {
      expect([part, last([ext('mine', part)], part)]).toEqual([part, ['mine']]);
    }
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
    expect(named.filter((t) => !isKnownTab(t))).toEqual([]);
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

  it('open the item whose sub-tab they point at', () => {
    const stops = steps.flatMap((s) => (s.spotlights ?? []).map((x) => ({ step: s.id, tab: x.tab ?? s.tab, item: x.item, selector: x.selector }))).filter((x) => x.selector.includes('data-section-tab'));
    expect(stops.length).toBeGreaterThan(0);
    expect(stops.filter((x) => !pageOfTab(x.tab)?.items.some((i) => i.id === x.item))).toEqual([]);
  });
});
