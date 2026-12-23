/** Policy sets: `/api/market/policies` (backend/app/market/market_policies/routes.py). The list of instruments, what holds and every edit come from there; nothing is written there. */
import { DEFAULT_SESSION_ID, type SheetEditOp } from 'features/core/session/api/session';
import { API_BASE } from 'lib/constants';
import type { Row } from '../market_rules/ruleEdits';

/** Instruments that only work together are parts of one block (backend/app/market/exchange/policy_instruments.json). */
export interface Block { block: string; group: string; title: string; about: string }
export interface Instrument {
  name: string;
  block: string;
  kind: 'number' | 'whole' | 'contract' | 'actor';
  units: string[];
  about: string;
  /** What holds without a row, of a part that a block can do without. */
  unstated?: string;
  /** A rate, real or nominal. */
  rate?: boolean;
  /** Component sheets whose standing plants it acts on; none = it acts only when something is built or financed. */
  plants?: string[];
  /** It is for lines of the grid only: a line, its owner, a type or all. */
  lines?: boolean;
  formulas: string[];
}
/** `plants`: the component sheet of what only plants that stand have; blank = projects have it too. */
export interface Target { name: string; kind: string; plants: string }
/** Whom a target and its regions reach. `out`: left out. `by`: the narrower row that holds there instead. */
export interface Reached { name: string; kind: 'project' | 'plant' | 'line'; out: boolean; by?: number | null }
export interface Contract { contract: string; kind: unknown; seller: unknown; buyer: unknown; price: unknown; price_unit: unknown; status: unknown }

/** A row of the set. `block`: null = no part reads the instrument. `on`: null = its word is neither yes nor no. */
export interface PolicyRow {
  row: number;
  instrument: string | null;
  applies_to: string | null;
  /** Names with commas between; `null` = everywhere. */
  region: string | null;
  leave_out: string[];
  reaches: Reached[];
  value: unknown;
  unit: string | null;
  from_year: number | string | null;
  to_year: number | string | null;
  source: string | null;
  terms: string | null;
  block: string | null;
  on: boolean | null;
  wrong: string | null;
}
/** A row that holds for a project or a plant. `over`: the wider rows it goes before. `unused`: its loan terms follow from risk, so it does nothing. */
export interface Held { instrument: string; row: number; place: string; applies_to: string; region: string | null; value: unknown; unit: string | null; over: number[]; read: boolean; unused: boolean }
export interface ProjectHeld { project: string; actors: string[]; loan_terms: string | null; held: Held[]; missing: Record<string, string[]>; wrong: string[] }
export type Use = 'needed' | 'optional' | 'unused';
export interface Asks { loan_terms: string; projects: string[]; blocks: Record<string, Record<Use, string[]>> }

export interface Policies {
  groups: { group: string; title: string }[];
  blocks: Block[];
  instruments: Instrument[];
  targets: Target[];
  contracts: Contract[];
  actors: string[];
  sets: { policy: string; rows: number; on: number }[];
  asks: Asks[];
  policy: string;
  year: number | null;
  rows: PolicyRow[];
  projects: ProjectHeld[];
  plants: { plant: string; actor: string; held: Held[] }[];
  regions: { name: string; buses: number }[];
  region_columns: string[];
  /** What to fill in, and where, for regions. */
  region_hint: string | null;
  look: Reached[] | null;
  unreached: string[];
  problems: string[];
}

export type Sheets = Record<string, readonly Row[]>;
export type Kind = 'values' | 'switch' | 'move' | 'copy' | 'rename' | 'delete';
export interface Plan { sheet: string; ops: SheetEditOp[]; notes: string[]; policy: string; renamed?: { from: string; to: string } }

async function ask<T>(path: string, body: Record<string, unknown>): Promise<T> {
  const resp = await fetch(`${API_BASE}/api/market/policies${path}`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ sessionId: DEFAULT_SESSION_ID, ...body }),
  });
  if (resp.ok) return resp.json() as Promise<T>;
  let detail: unknown = resp.statusText;
  try { detail = (await resp.json())?.detail ?? detail; } catch { /* no JSON body */ }
  throw new Error(typeof detail === 'string' ? detail : JSON.stringify(detail));
}

/** The policy sets of the sheets as they are here: an edit may still be on its way to the session. `look`: a target not stated yet, to see whom it would reach. */
export const getPolicies = (sheets: Sheets, policy: string, year: number | null, look?: { instrument: string; applies_to: string; region: string; leave_out: string }) =>
  ask<Policies>('', { sheets, policy, year, ...(look ? { look } : {}) });
/** A choice as edits of the sheet, the same that the MCP tools make. */
export const planPolicy = (sheets: Sheets, kind: Kind, choice: Record<string, unknown>) => ask<Plan>('/plan', { sheets, kind, choice });
