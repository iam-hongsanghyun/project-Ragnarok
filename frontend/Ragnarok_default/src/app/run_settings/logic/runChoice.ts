/**
 * What a run solves, as the run box shows it: exactly one thing, and the conditions of that solve. The list and every reason come from the backend (`GET /api/session/run-choices`);
 * here is only which row a page stands for, and how the blocks of a choice go over the settings of a run.
 */
import type { ScenarioPreset } from 'app/types';
import type { AdvancedSolveOptions, IterativeExpansionOptions } from 'app/project_settings/logic/advancedSolve';

/** An action that a way of running may not have. */
export type RunAction = 'dryRun' | 'forceLp' | 'exportLp' | 'queueNext' | 'scenario';

export interface RunChoiceRow {
  id: string;
  label: string;
  hint: string;
  chosen: boolean;
  /** A condition: what is chosen takes it at all. What it does not take is not shown, unless the project has it on. */
  accepted: boolean;
  /** It goes with what is chosen and nothing it needs is missing. */
  available: boolean;
  /** Why it is not, in the words of the run. */
  reasons: string[];
  /** The page where it is set, in words, and the item that opens it. */
  place: string;
  item: string;
  way: 'queue' | 'chain' | 'companies' | 'flow';
  notes: string[];
  /** The actions it does not have, each with the reason. */
  without: Partial<Record<RunAction, string>>;
}

/** Something of the model that is in every run of it; `holds` is blank when there is none. */
export interface RunModelRow { id: string; label: string; holds: string; place: string; item: string }

/** What a run with these blocks differs in from the settings of the project: run option to its block. */
export type RunBlocks = Record<string, unknown>;

export interface RunChoiceList {
  /** Null when the project has several things to solve on and none was named. */
  solve: string | null;
  /** Those, by id. */
  several: string[];
  with: string[];
  ok: boolean;
  reasons: string[];
  /** What the model and its settings are refused for with every choice. */
  problems: string[];
  what: RunChoiceRow[];
  how: RunChoiceRow[];
  add: RunChoiceRow[];
  model: RunModelRow[];
  /** On in the project, and not shown while the experimental functions are off. */
  left: string[];
  options: RunBlocks;
}

/** The choice as the box starts it. */
export interface RunStart { solve: string; with: string[]; way: RunChoiceRow['way']; blocks: RunBlocks; forceLp: boolean; dryRun: boolean }

export const GRID = 'grid';

/** It reads none of the settings of a run: no conditions, and starting it stores nothing. */
export const hasOwnSettings = (row: RunChoiceRow | null): boolean => row?.way === 'companies' || row?.way === 'flow';

/** The open page: its function and its item. */
export interface OpenPage { fn: string; item: string }

/** What the open page stands for: the row of its item, else the only row of its function. */
export function rowOfPage(what: readonly RunChoiceRow[], page: OpenPage | null, functionOfItem: (item: string) => string | undefined): RunChoiceRow | null {
  if (!page) return null;
  const own = what.find((r) => r.id !== GRID && r.item === page.item);
  if (own) return own;
  const sameFunction = what.filter((r) => r.id !== GRID && functionOfItem(r.item) === page.fn);
  return sameFunction.length === 1 ? sameFunction[0] : null;
}

const isBlock = (value: unknown): value is Record<string, unknown> => typeof value === 'object' && value !== null && !Array.isArray(value);
const isOn = (value: unknown): boolean => (isBlock(value) ? value.enabled === true : Boolean(value));

/** The block switches something on: itself, or one of its parts. */
const switchesOn = (value: unknown): boolean => isOn(value) || (isBlock(value) && isBlock(value.parts) && Object.values(value.parts).some(isOn));

/** What a start leaves in the settings of the project: only what it switched off. What it switched on holds for this one run, so it is not on in later runs. */
export const blocksToKeep = (blocks: RunBlocks): RunBlocks => Object.fromEntries(Object.entries(blocks).filter(([, block]) => !switchesOn(block)));

/** The run settings with the blocks of a choice over them. A block that is not one of these settings is left out. */
export function withBlocks<T extends Partial<ScenarioPreset>>(preset: T, blocks: RunBlocks): T {
  const out: Record<string, unknown> = { ...preset };
  Object.entries(blocks).forEach(([key, block]) => {
    if (key in out && isBlock(block)) out[key] = { ...(isBlock(out[key]) ? (out[key] as Record<string, unknown>) : {}), ...block };
  });
  return out as unknown as T;
}

/** The two switches of a choice that are settings of the solver. Only on or off is taken over; the rest stays as it is set. */
export function advancedWithBlocks(now: AdvancedSolveOptions, blocks: RunBlocks, iterative: () => IterativeExpansionOptions): AdvancedSolveOptions {
  const next = { ...now };
  if ('twoStage' in blocks) next.twoStage = isOn(blocks.twoStage) ? true : undefined;
  if ('iterativeExpansion' in blocks) next.iterativeExpansion = { ...(now.iterativeExpansion ?? iterative()), enabled: isOn(blocks.iterativeExpansion) };
  return next;
}
