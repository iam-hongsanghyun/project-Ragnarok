/** The rules of the top bar's areas: what goes where, and which areas show. */
import { describe, expect, it } from '@jest/globals';
import { TUTORIALS } from 'features/training/logic/catalog';
import { areaOfManifest, groupViews, type ViewEntry } from './areas';
import { TAB_MODULES, parseEnabledModules } from './registry';
import { viewsOnOffer } from './viewsOnOffer';
import type { ExternalTabModule } from './external/types';

const ext = (id: string, area?: string, enabled = true): ExternalTabModule => ({
  manifest: { id, label: id, area }, files: {}, enabled, installedAt: '',
});
const groups = (csv?: string, external: ExternalTabModule[] = []) => groupViews(viewsOnOffer(parseEnabledModules(csv), external));
const ids = (views: ViewEntry[]) => views.map((v) => v.id);
const layout = (g: ReturnType<typeof groups>) => Object.fromEntries(g.areas.map((a) => [a.id, ids(a.views)]));

describe('grouping', () => {
  it('puts every view in its area, in order', () => {
    expect(layout(groups())).toEqual({
      model: ['Data', 'Build', 'Model', 'Composites', 'Forge'],
      setup: ['Market', 'ControlPanel', 'Chain'],
      results: ['Analytics', 'PostAnalysis', 'Reporting', 'History'],
      risk: ['PhysicalRisk', 'Siting', 'Screening'],
    });
    expect(ids(groups().single)).toEqual(['Training', 'Plugins', 'Settings']);
  });

  it('shows every registered module exactly once, with an icon and a hint', () => {
    const g = groups(TAB_MODULES.map((m) => m.id).join(','));
    const views = [...g.areas.flatMap((a) => a.views), ...g.single];
    expect(new Set(ids(views)).size).toBe(views.length);
    for (const m of TAB_MODULES.filter((x) => x.id !== 'MarketSim')) expect(ids(views)).toContain(m.id);
    for (const v of views) { expect(v.icon).toBeTruthy(); expect(v.hint).toBeTruthy(); }
  });

  it('gives the actor market one place: under the Chain tab, or in a tab of its own without that module', () => {
    expect(layout(groups('Chain,MarketSim')).setup).toEqual(['Market', 'Chain']);
    expect(layout(groups('MarketSim')).setup).toEqual(['Market', 'MarketSim']);
  });

  it('hides an area whose views are all switched off, and leaves the core views', () => {
    const g = groups('');
    expect(layout(g)).toEqual({ model: ['Build', 'Model'], setup: ['Market'], results: ['Analytics', 'History'] });
    expect(ids(g.single)).toEqual(['Plugins', 'Settings']);
  });
});

describe('external modules', () => {
  it('go to the area they name, after its own views', () => {
    expect(layout(groups(undefined, [ext('mine', 'results')])).results).toEqual(['Analytics', 'PostAnalysis', 'Reporting', 'History', 'mine']);
    expect(areaOfManifest(' Risk ')).toBe('risk');
  });

  it('go to More without a known area, and More exists only then', () => {
    expect(layout(groups()).more).toBeUndefined();
    expect(layout(groups(undefined, [ext('off', undefined, false)])).more).toBeUndefined();
    expect(layout(groups(undefined, [ext('a'), ext('b', 'bar'), ext('c', 'nowhere')])).more).toEqual(['a', 'b', 'c']);
  });
});

it('every training stop that points at a view names a view that exists', () => {
  const g = groups();
  const views = [...g.areas.flatMap((a) => a.views), ...g.single].map((v) => `nav-${v.id.toLowerCase()}`);
  const named = TUTORIALS.flatMap((t) => t.steps).flatMap((s) => s.spotlights ?? [])
    .map((stop) => /data-tour="(nav-[^"]+)"/.exec(stop.selector)?.[1]).filter(Boolean);
  expect(named.length).toBeGreaterThan(0);
  for (const name of named) expect(views).toContain(name);
});
