/**
 * Settings of a function that the model carries in a sheet of its own, apart from the scenarios. Each function states them in its `offers.ts`
 * (`modelSettings`); opening a model reads them, a change writes the sheet.
 */
import { allOf, has, use } from 'app/register/register';
import type { CarbonScheduleProfile, ConstraintSpec, WorkbookModel } from 'app/types';

export interface ModelSettings {
  /** The text of the custom constraints. */
  customDsl: string;
  /** The saved carbon price schedules. */
  carbonLibrary: CarbonScheduleProfile[];
}

export type ModelSetting = {
  [K in keyof ModelSettings]: {
    key: K;
    read: (model: WorkbookModel) => ModelSettings[K];
    write: (model: WorkbookModel, value: ModelSettings[K]) => WorkbookModel;
  };
}[keyof ModelSettings];

interface AnySetting { key: keyof ModelSettings; read: (model: WorkbookModel) => unknown; write: (model: WorkbookModel, value: unknown) => WorkbookModel }
const settings = () => allOf('modelSettings') as unknown as AnySetting[];

/** Without the function its setting is blank, and the sheet of the model stays as it is. */
export function readModelSettings(model: WorkbookModel): ModelSettings {
  return { customDsl: '', carbonLibrary: [], ...Object.fromEntries(settings().map((s) => [s.key, s.read(model)])) };
}

/** The model with these settings in its sheets; the same object when it has them. */
export function writeModelSettings(model: WorkbookModel, value: ModelSettings): WorkbookModel {
  return settings().reduce((now, s) => (
    JSON.stringify(s.read(now)) === JSON.stringify(value[s.key]) ? now : s.write(now, value[s.key])
  ), model);
}

/** The custom constraints as the run takes them, and what stops a run because it cannot be read. */
export const dslToSpecs = (text: string): ConstraintSpec[] => (has('constraints.dslToSpecs') ? use('constraints.dslToSpecs')(text) : []);
export const dslRunProblem = (text: string): string | null => (has('constraints.dslRunProblem') ? use('constraints.dslRunProblem')(text) : null);
