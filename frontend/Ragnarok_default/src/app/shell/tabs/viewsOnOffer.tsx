/** The menu bar as a workspace shows it: the functions of every part, and the external modules that are switched on. */
import React from 'react';
import type { WorkspaceTab } from 'app/types';
import { lineIcon } from 'app/components/lineIcon';
import { partOfManifest, PARTS, RIGHT_PARTS, type PartId } from './parts';
import type { ExternalTabModule } from './external/types';
import { FUNCTIONS, tabsOf } from './registry';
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
}
export interface Part { id: PartId; label: string; views: ViewEntry[] }
export interface ViewGroups {
  parts: Part[];
  /** The entries at the right of the bar. */
  single: ViewEntry[];
}

// Shared by all external modules (their code carries no icon): a hexagonal node, a unit that docks into the app.
const EXTERNAL_ICON = lineIcon(<>
  <path d="M10 3 15.6 6.3v6.6L10 16.2 4.4 12.9V6.3Z" />
  <circle cx="10" cy="9.8" r="1.7" />
</>);

const entryOf = (f: FunctionMenu): ViewEntry => ({ id: f.id, label: f.label, hint: f.hint, icon: f.icon, tabs: tabsOf(f), action: f.action });

/** The functions of a part come in the order of the registry, then its external modules by the order they state. */
export function viewsOnOffer(external: readonly ExternalTabModule[]): ViewGroups {
  const modules = external.filter((m) => m.enabled).map((m) => m.manifest).sort((a, b) => (a.order ?? 200) - (b.order ?? 200));
  return {
    parts: PARTS.map(({ id, label }) => ({
      id,
      label,
      views: [
        ...FUNCTIONS.filter((f) => f.id.startsWith(`${id}/`)).map(entryOf),
        ...modules.filter((m) => partOfManifest(m.area) === id)
          .map((m) => ({ id: m.id, label: m.label, hint: m.hint ?? m.label, icon: EXTERNAL_ICON, tabs: [m.id] })),
      ],
    })),
    single: RIGHT_PARTS.flatMap((id) => FUNCTIONS.filter((f) => f.id === id).map(entryOf)),
  };
}
