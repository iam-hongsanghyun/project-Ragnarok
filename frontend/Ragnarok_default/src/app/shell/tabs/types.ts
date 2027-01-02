/** What a function of a part states about itself in the `menu.tsx` of its folder. */
import type React from 'react';
import type { Name } from 'app/register/register';
import type { WorkspaceTab } from 'app/types';
import type { AppParts } from './appParts';
import type { PartId, RightPartId } from './parts';
import type { SectionProps } from './sectionProps';

/** `<part>/<function>`; a part at the right of the bar is its own function. Never changes: saved projects and tabs hold it. */
export type FunctionId = `${PartId}/${string}` | RightPartId;

interface ItemBase {
  /** Never changes: links, tours, setting problems and saved projects name it. */
  id: string;
  label: string;
  /** What of another function it draws with. Without that function it is not in the menus. */
  needs?: readonly Name[];
}
/** A whole view, drawn while `tab` is the open tab. */
export interface ViewItem extends ItemBase { tab: WorkspaceTab; view: (app: AppParts) => React.ReactNode }
/** A section, drawn on the page of its function. */
export interface SectionItem extends ItemBase {
  render: (props: SectionProps) => React.ReactNode;
  /** The section brings its own frame and scrolling. */
  plain?: boolean;
  /** The study is stated here and carried out by the next run, so there is nothing to see before one. */
  withNextRun?: boolean;
}
export type MenuItem = ViewItem | SectionItem;
export const isView = (item: MenuItem): item is ViewItem => 'tab' in item;

export interface FunctionMenu {
  id: FunctionId;
  /** Its folder below `src`, which is its place in the menu: `<group>/<part>/<function>`, or `<group>/<function>` without a part between. */
  folder: string;
  /** Its place among the functions of its part, in the order of use. */
  order: number;
  /** Name in the menu of the part. */
  label: string;
  /** One line on what it is for, shown under the name. */
  hint: string;
  /** The hint while the experimental items of the function are hidden, for a hint that names them. */
  hintWithoutExperimental?: string;
  /** Glyph (use `lineIcon`). */
  icon: React.ReactNode;
  /** What the function shows. More than one: its page lets the user choose. Empty: `action` does the work. */
  items: readonly MenuItem[];
  /** The entry opens a dialog over the open view: the id of the dialog. */
  action?: string;
  /** Where the open item is kept in the project; `ui:menu:<id>` when not stated. */
  storageKey?: string;
  /** Stored runs beside each other, in the view of this function; a Flow shows the runs of its cases with it. */
  ComparedRuns?: React.ComponentType<{ runs: string[] }>;
}
