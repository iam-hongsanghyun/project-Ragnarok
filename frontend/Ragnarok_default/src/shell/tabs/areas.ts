/**
 * The areas of the top bar: a short list the many views are grouped under.
 *
 * Every view names its place itself: core views in `coreViews.tsx`, first-party modules in their manifest,
 * external modules in `tabmodule.json`.
 */
import type React from 'react';

/** The four areas, in bar order. */
export const MAIN_AREAS = ['model', 'setup', 'results', 'risk'] as const;
export type MainAreaId = typeof MAIN_AREAS[number];
/** An area of the bar. `more` holds external modules that name none of the four. */
export type AreaId = MainAreaId | 'more';
/** Where a view belongs: an area, or `bar` for an entry of its own at the right of the top bar. */
export type ViewPlace = AreaId | 'bar';

export const AREA_LABEL: Readonly<Record<AreaId, string>> = {
  model: 'Model',
  setup: 'Setup',
  results: 'Results',
  risk: 'Risk & Siting',
  more: 'More',
};

/** One view as the bar and its menus show it. */
export interface ViewEntry {
  id: string;
  label: string;
  hint: string;
  icon: React.ReactNode;
  /** Position within its area. */
  order: number;
  place: ViewPlace;
}

export interface Area {
  id: AreaId;
  label: string;
  views: ViewEntry[];
}

export interface ViewGroups {
  areas: Area[];
  /** The views with an entry of their own at the right of the bar. */
  single: ViewEntry[];
}

/** The area an external module's manifest names, in any case; anything else goes to `more`. */
export function areaOfManifest(area: unknown): AreaId {
  const name = typeof area === 'string' ? area.trim().toLowerCase() : '';
  return MAIN_AREAS.find((a) => a === name) ?? 'more';
}

/** Group the views on offer. An area without views is left out. */
export function groupViews(views: readonly ViewEntry[]): ViewGroups {
  const inPlace = (place: ViewPlace) => views.filter((v) => v.place === place).sort((a, b) => a.order - b.order);
  const areas = ([...MAIN_AREAS, 'more'] as AreaId[])
    .map((id) => ({ id, label: AREA_LABEL[id], views: inPlace(id) }))
    .filter((area) => area.views.length > 0);
  return { areas, single: inPlace('bar') };
}
