/**
 * Tab-module contract — the shape every first-party module tab declares.
 *
 * A MODULE is a built-in Ragnarok tab that is not required for the core
 * modelling loop (edit workbook → run → read results) and can therefore be
 * switched off per workspace from Settings → Modules. A module is NOT a
 * plugin: plugins (`features/core/extensions/`, the Plugins tab) are third-party
 * extensions loaded at runtime; modules are first-party code compiled into
 * the app and merely toggled. Keep the two vocabularies disjoint.
 *
 * Core tabs — Welcome, Build, Model, Market & Policy, Settings, Analytics,
 * History (with the queue) and Plugins — are never modules and cannot be
 * disabled.
 */
import type React from 'react';
import type { WorkspaceTab } from 'lib/types';
import type { MainAreaId } from './areas';

/** The tabs that are modules. A subset of WorkspaceTab by construction. */
export type TabModuleId =
  | 'Data'
  | 'Forge'
  | 'PhysicalRisk'
  | 'Siting'
  | 'Screening'
  | 'Composites'
  | 'ControlPanel'
  | 'Chain'
  | 'MarketSim'
  | 'PostAnalysis'
  | 'Reporting'
  | 'Training';

export interface TabModuleDefinition {
  /** The WorkspaceTab this module owns — one module, one tab. */
  id: TabModuleId & WorkspaceTab;
  /** Name in the menu, e.g. "Physical Risk". */
  label: string;
  /** One line on what the view is for, shown under the name in the menu. */
  hint: string;
  /** A sentence for the Settings → Modules manager: what turning it on buys. */
  description: string;
  /** Glyph for Settings → Modules, and for the menu of its area (use `lineIcon`). */
  icon: React.ReactNode;
  /** The area of the top bar whose menu holds the view; `bar` = an entry of its own at the right of the bar. */
  area: MainAreaId | 'bar';
  /**
   * Position within the area. Core views sit at fixed positions (Build 10, Model 20,
   * Market 40, Analytics 60, History 100, Plugins 110, Settings last); modules
   * interleave by this value, so enabling or disabling one never reshuffles the rest.
   */
  order: number;
  /** Hidden until the user turns it on in Settings → Modules; the others are on until turned off. */
  defaultOff?: boolean;
}
