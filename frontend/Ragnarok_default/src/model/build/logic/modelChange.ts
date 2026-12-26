/** What a transform of the whole model returns: the new model, and its size before and after. */
import type { WorkbookModel } from 'app/types';

export interface Counts { snapshots: number; buses: number; weightedHours: number }

export interface TransformResult {
  model: WorkbookModel;
  before: Counts;
  after: Counts;
  /** merge only: what was merged in. */
  merged?: Counts;
}

/** One line for the status bar / preview: what a transform did to the model. */
export function describeChange(before: Counts, after: Counts): string {
  return `${before.snapshots} to ${after.snapshots} snapshots, ${before.buses} to ${after.buses} buses, `
    + `weighted hours ${before.weightedHours} to ${after.weightedHours}`;
}
