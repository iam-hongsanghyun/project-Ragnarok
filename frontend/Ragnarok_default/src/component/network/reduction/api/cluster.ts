import type { WorkbookModel } from 'app/types';

/** Component counts before/after a clustering reduction. */
export interface ClusterCounts {
  buses: number;
  lines: number;
  transformers: number;
  links: number;
  generators: number;
  loads: number;
  storageUnits: number;
  stores?: number;
  shuntImpedances?: number;
}

/** Result of POST /api/transform/cluster — the reduced model + a busmap. */
export interface ClusterResult {
  model: WorkbookModel;
  busmap: Record<string, string>;
  method: string;
  /** The bus column grouped on (e.g. "province"), when the by-column method was used. */
  groupByColumn?: string | null;
  /** One-port components collapsed by carrier (e.g. ["Generator", "StorageUnit"]). */
  aggregatedComponents?: string[];
  before: ClusterCounts;
  after: ClusterCounts;
  /** Bus text attributes (e.g. carrier, unit) that disagreed within a cluster
   *  and were merged by keeping the most common value. */
  resolvedConflicts?: string[];
}
