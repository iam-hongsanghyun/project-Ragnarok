/** Policy sets: `/api/market/policies` (backend/market/policy/support/market_policies/routes.py). The list of instruments, what holds and every edit come from there; nothing is written there. */
import { PLACE_SESSION } from 'app/place/session';
import { type SheetEditOp } from 'app/session/api/session';
import { API_BASE } from 'app/constants';
import type { Row } from 'app/market_cards/sheetRows';

/** Instruments that only work together are parts of one block (backend/market/policy/support/policy_instruments.json). */
export interface Block { block: string; group: string; title: string; about: string }
export interface Instrument {
  name: string;
  block: string;
  kind: 'number' | 'whole' | 'contract' | 'offer' | 'actor';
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
  /** Which row holds where several fit, the smallest first. */
  priority?: number | string | null;
  block: string | null;
  on: boolean | null;
  wrong: string | null;
}
/** A row that holds for a project or a plant. `over`: the wider rows it goes before. `unused`: it does nothing for `why_unused`, or because the loan terms follow from risk. */
export interface Held { instrument: string; row: number; place: string; applies_to: string; region: string | null; value: unknown; unit: string | null; over: number[]; read: boolean; unused: boolean;
  /** The value of the project itself, which holds without the policy, where the server says it. */
  without?: number | string; why_unused?: string }
export interface ProjectHeld { project: string; actors: string[]; loan_terms: string | null; held: Held[]; missing: Record<string, string[]>; wrong: string[] }
export type Use = 'needed' | 'optional' | 'unused';
export interface Asks { loan_terms: string; projects: string[]; blocks: Record<string, Record<Use, string[]>> }

/** One policy: how it applies and how its yearly limits are shared out. Blank = not stated; `year` null = every year without a row of its own. */
export interface BlockRule {
  block: string;
  /** Some row of it is switched on. */
  on: boolean;
  applies: string;
  allocation: string | null;
  budget_counts: string | null;
  carry_over: string | null;
  /** What it costs is known, so it can have a limit of cost. */
  costed: boolean;
  /** What a project selected by its bid is paid: `stated`, `own_bid` or `last_bid`. */
  pays: string;
  highest_bid: number | null;
  /** A project can be paid its bid: the value is an amount of money. `bid_unit`: of every bid for it, paid or only setting the order. */
  can_bid: boolean;
  bid_unit: string | null;
  /** What a limit on cost counts: `gross` or `net` of what comes back. */
  cost_basis: string;
  /** What a seller who weighs a ppa expects from it where a bid pays it (currency/MW); null = 0. */
  fallback_worth: number | null;
  limits: { year: number | null; cost: number | null; mw: number | null; mwh: number | null; projects: number | null }[];
}
/** `blocks` in the order automatic ones are taken. `forbidden`: pairs that do not go together. `needs`: the first is only had with the second. */
export interface Rules {
  blocks: BlockRule[]; max_policies: number | null; forbidden: [string, string][]; needs: [string, string][]; active: boolean;
  modes: string[]; allocations: string[]; counts: string[]; payments: string[]; bases: string[]; problems: string[]; notes: string[];
}
/** A combination a project may have. `if_refused`: open only once these automatic policies were refused. `break_even_bid`: at which equity earns just its required return, in `bid_unit`. */
export interface PolicyOption {
  combination: string; available: string; why: string | null; if_refused: string | null; needs_bid: string | null;
  needed_price: number | null; expected_price: number | null; equity_profit: number | null;
  debt_share: number | null; loan_rate: number | null; tenor: number | null; dscr: number | null;
  buildable_mw: number; equity_profit_at_decision?: number | null; invested?: number | null; equity_invested?: number | null;
  break_even_bid?: number | null; bid_unit?: string | null; highest_bid?: number | null; bid_why?: string | null;
  /** What a selected project is paid; the profits above are at the stated value. For a bid, the profit gained per unit just above break-even (currency/MW on the day of the decision). */
  pays?: string | null; break_even_profit?: number | null; profit_per_bid_unit?: number | null; bid_profit_linear?: string | null;
  /** The ppa the project would sign alone, and the certificate price its income is worked out with. */
  buyer?: string | null; contract_price?: number | null; contract_mw?: number | null; contract_mwh?: number | null; certificate_price?: number | null;
}

export interface Policies {
  rules: Rules;
  groups: { group: string; title: string }[];
  blocks: Block[];
  instruments: Instrument[];
  targets: Target[];
  contracts: Contract[];
  /** Names in RAGNAROK_SimPpaOffers. */
  offers: string[];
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
export type Kind = 'values' | 'switch' | 'move' | 'copy' | 'rename' | 'delete' | 'rules' | 'order' | 'pair' | 'limit';
/** `also`: the edits of the other sheets of a set that is copied, renamed or deleted. */
export interface Plan { sheet: string; ops: SheetEditOp[]; notes: string[]; policy: string; renamed?: { from: string; to: string }; also?: { sheet: string; ops: SheetEditOp[] }[] }

async function ask<T>(path: string, body: Record<string, unknown>): Promise<T> {
  const resp = await fetch(`${API_BASE}/api/market/policies${path}`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ sessionId: PLACE_SESSION, ...body }),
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
/** Every combination of policies a project may have, with its finance. The rest of the project is read from the session, so its edits must have arrived. */
export const getOptions = (sheets: Sheets, project: string, policy: string, year: number | null, actor: string) =>
  ask<{ options: PolicyOption[] }>('/options', { sheets, project, policy, year, actor: actor || null });
