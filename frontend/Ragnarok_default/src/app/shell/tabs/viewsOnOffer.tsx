/** The menu bar as a workspace shows it: the functions of every group and part, and the external modules that are switched on. */
import React from 'react';
import type { WorkspaceTab } from 'app/types';
import { lineIcon } from 'app/components/lineIcon';
import { isExperimentalFunction } from 'app/project_settings/logic/experimental';
import { GROUPS, partOfManifest, RIGHT_PARTS, type GroupId, type PartId } from './parts';
import type { ExternalTabModule } from './external/types';
import { isShown, shownItems } from './hidden';
import { FUNCTIONS, menuOf, tabsOf } from './registry';
import type { FunctionMenu } from './types';

/** One entry of a menu. */
export interface ViewEntry {
  /** The function (`policy/carbon`), or the id of an external module. */
  id: string;
  label: string;
  hint: string;
  icon: React.ReactNode;
  /** Every tab that belongs to the entry; empty for one that opens a dialog. */
  tabs: WorkspaceTab[];
  action?: FunctionMenu['action'];
  /** True when every item of this function is marked experimental. */
  experimental?: boolean;
}
export interface Part { id: PartId; label: string; views: ViewEntry[] }
export interface Group {
  id: GroupId;
  label: string;
  /** The parts, each with its functions. */
  parts: Part[];
  /** The functions that stand in the group itself, below its parts. */
  views: ViewEntry[];
}
/** Everything a group opens, whichever part it is in. */
export const viewsOf = (group: Group): ViewEntry[] => [...group.parts.flatMap((p) => p.views), ...group.views];

export interface ViewGroups {
  groups: Group[];
  /** The entries at the right of the bar. */
  single: ViewEntry[];
}

// Shared by all external modules (their code carries no icon): a hexagonal node, a unit that docks into the app.
const EXTERNAL_ICON = lineIcon(<>
  <path d="M10 3 15.6 6.3v6.6L10 16.2 4.4 12.9V6.3Z" />
  <circle cx="10" cy="9.8" r="1.7" />
</>);

const entryOf = (f: FunctionMenu, showExperimental: boolean): ViewEntry => ({
  id: f.id,
  label: f.label,
  hint: (shownItems(f, showExperimental).length < f.items.length && f.hintWithoutExperimental) || f.hint,
  icon: f.icon,
  tabs: tabsOf(f),
  action: f.action,
  experimental: isExperimentalFunction(f.id, f.items.map((i) => i.id)) || undefined,
});

export interface ViewsOnOfferOptions {
  /** The switch of the experimental functions (default true when omitted). Off leaves them out, with every part and group that has nothing else. */
  showExperimental?: boolean;
}

/** The functions of a part come in the order of the registry, then its external modules by the order they state. */
export function viewsOnOffer(
  external: readonly ExternalTabModule[],
  { showExperimental = true }: ViewsOnOfferOptions = {},
): ViewGroups {
  const modules = external.filter((m) => m.enabled).map((m) => m.manifest).sort((a, b) => (a.order ?? 200) - (b.order ?? 200));
  const ofPart = (id: string): ViewEntry[] => modules.filter((m) => partOfManifest(m.area) === id)
    .map((m) => ({ id: m.id, label: m.label, hint: m.hint ?? m.label, icon: EXTERNAL_ICON, tabs: [m.id] }));
  const functions = (group: string, part?: string) => FUNCTIONS
    .filter((f) => menuOf(f).group === group && menuOf(f).part === part && isShown(f, showExperimental))
    .map((f) => entryOf(f, showExperimental));
  return {
    groups: GROUPS.map(({ id, label, parts }) => ({
      id,
      label,
      parts: parts.map((p) => ({ ...p, views: [...functions(id, p.id), ...ofPart(p.id)] })).filter((p) => p.views.length > 0),
      views: [...functions(id), ...(parts.length > 0 ? [] : ofPart(id))],
    })).filter((g) => viewsOf(g).length > 0),
    single: RIGHT_PARTS.flatMap((id) => FUNCTIONS.filter((f) => f.id === id && isShown(f, showExperimental)).map((f) => entryOf(f, showExperimental))),
  };
}
