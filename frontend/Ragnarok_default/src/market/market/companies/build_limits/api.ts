/** Limits on new capacity (`RAGNAROK_SimBuildLimits`): `POST /api/market/capacity-limits` (backend/market/market/companies/build_limits/routes.py). */
import { ask } from 'app/expansion/api';
import type { SheetEditOp } from 'app/session/api/session';

export type LimitKind = 'total' | 'building' | 'connection';
export interface LimitRow {
  /** Place in the sheet, from 1. */
  row: number;
  kind: string; applies_to: string; bus: string | null; region: string | null; mw: number | null; from_year: number | null; to_year: number | null; source: string | null;
  /** Of a yearly limit; null: in order. */
  queue?: string | null;
  /** Why a run refuses the row; `remark`: it holds for nothing. */
  wrong: string | null; remark: string | null;
  /** Of a total, in MW at the start of a run; null: not a total, or not in force from the year on. `left`: what may still stand from `year` on. */
  year: number | null; standing: number | null; building: number | null; waiting: number | null; left: number | null; tightest_year: number | null;
}
export interface CapacityLimits {
  sheet: string; year: number | null; rows: LimitRow[]; notes: string[]; carriers: string[]; buses: string[]; regions: string[]; region_hint: string | null;
}
export interface LimitChoice { kind: LimitKind; applies_to: string; bus?: string; region?: string; from_year?: string; to_year?: string; mw: string | null; source?: string }
export interface LimitPlan { sheet: string; ops: SheetEditOp[]; notes: string[] }

const LIMITS_PATH = '/api/market/capacity-limits';

export const getLimits = (year: number | null) => ask<CapacityLimits>(LIMITS_PATH, { year });
/** A new limit as edits of the sheet, the same that the MCP tool makes. */
export const planLimit = (choice: LimitChoice) => ask<LimitPlan>(`${LIMITS_PATH}/plan`, { choice });
