/**
 * A choice of a rule as edits of its sheet. Only the cells that change are touched: rows and columns that are not named stay.
 * The MCP tools make the same edits on the server (backend/app/market/market_rules/market_edit.py, rules_edit.py).
 */
import type { SheetEditOp } from 'features/core/session/api/session';
import type { Asked, MarketName } from './api';

export type Row = Record<string, unknown>;
export type Sheets = Record<string, unknown>;
export type OnEdit = (sheet: string, ops: SheetEditOp[]) => Promise<void>;
/** A row with its place in the sheet, from 0. */
export interface Placed { at: number; row: Row }

export const MARKET = 'RAGNAROK_SimMarket';
export const ACTORS = 'RAGNAROK_SimActors';
export const RULES = 'RAGNAROK_SimRules';
export const VALUES = 'RAGNAROK_SimRuleValues';
export const DOCUMENTS = 'RAGNAROK_SimRuleDocuments';
export const RESERVE = 'reserve.';

const YES = ['true', 'yes', '1', '1.0'];
const NO = ['false', 'no', '0', '0.0'];
const NONE: readonly Row[] = [];

export const rowsOf = (model: Sheets, sheet: string): readonly Row[] => (Array.isArray(model[sheet]) ? (model[sheet] as Row[]) : NONE);
export const text = (value: unknown) => (value === null || value === undefined ? '' : String(value).trim());
export const placed = (rows: readonly Row[], fits: (row: Row) => boolean): Placed[] => rows.map((row, at) => ({ at, row })).filter((p) => fits(p.row));
export const setCell = (at: number, column: string, value: unknown): SheetEditOp[] => [{ op: 'set', row: at, column, value: value === '' ? null : value }];
export const removeRows = (at: number[]): SheetEditOp[] => (at.length ? [{ op: 'deleteRows', rows: at }] : []);
/** A new row with the cells that have a value. */
export const newRow = (cells: Row): SheetEditOp[] => [{ op: 'addRow', values: Object.fromEntries(Object.entries(cells).filter(([, v]) => text(v) !== '')) }];

/** What a typed number is; `null`: it is none. */
export const numberOf = (typed: string): number | null => (typed.trim() !== '' && Number.isFinite(Number(typed)) ? Number(typed) : null);

// ── the market ───────────────────────────────────────────────────────────────

/** The product and item of `reserve.<item>` (product '') and `reserve.<product>.<item>`. */
export function reserveName(name: string): { product: string; item: string } | null {
  if (!name.startsWith(RESERVE)) return null;
  const rest = name.slice(RESERVE.length);
  const dot = rest.lastIndexOf('.');
  return dot < 0 ? { product: '', item: rest } : { product: rest.slice(0, dot).trim(), item: rest.slice(dot + 1) };
}

/** The entry a name in the sheet belongs to; none: no part of the market reads it. */
export function entryOf(names: readonly MarketName[], name: string): MarketName | undefined {
  const own = names.find((n) => n.name === name);
  if (own) return own.product === 'only' ? undefined : own;
  const reserve = reserveName(name);
  return reserve?.product ? names.find((n) => n.name === RESERVE + reserve.item && n.product !== 'never') : undefined;
}

/** How a value reads in a list of choices: yes and no in their one spelling. */
export function spelled(entry: MarketName, value: unknown): string {
  const v = text(value);
  if (entry.kind !== 'yesno') return v;
  return YES.includes(v.toLowerCase()) ? 'yes' : NO.includes(v.toLowerCase()) ? 'no' : v;
}

/** Why a value does not fit its name; `null`: it does, or it is blank. */
export function misfit(entry: MarketName, value: unknown): string | null {
  const v = spelled(entry, value);
  if (!v || entry.kind === 'text') return null;
  if (entry.kind === 'choice' || entry.kind === 'yesno') {
    const known = entry.kind === 'yesno' ? ['yes', 'no'] : (entry.choices ?? []).map((c) => c.value);
    return known.includes(v) ? null : `${v} is not one of ${known.join(', ')}`;
  }
  const n = numberOf(v);
  if (n === null) return `${v} is not a number`;
  if (entry.kind === 'whole' && !Number.isInteger(n)) return `${v} is not a whole number`;
  const { least = -Infinity, most = Infinity, above = -Infinity, below = Infinity } = entry;
  return n < least || n > most || n <= above || n >= below ? `${v} must be ${limits(entry)}` : null;
}

export const limits = (e: MarketName) => [
  e.least !== undefined && `${e.least} or more`, e.above !== undefined && `above ${e.above}`, e.most !== undefined && `${e.most} or less`, e.below !== undefined && `below ${e.below}`,
].filter(Boolean).join(' and ');

/** The value as the sheet holds it: a number as a number. */
export const cellOf = (entry: MarketName, typed: string): unknown => (entry.kind === 'number' || entry.kind === 'whole' ? numberOf(typed) : typed.trim() || null);

export const stateMarket = (name: string, entry: MarketName, typed: string, from = ''): SheetEditOp[] =>
  newRow({ name, value: cellOf(entry, typed), unit: entry.unit === '-' ? '' : entry.unit, from_date: from });

// ── the companies ────────────────────────────────────────────────────────────

export const isOn = (row: Row) => text(row.active) === '' || YES.includes(text(row.active).toLowerCase());

export const ruleRow = (rows: readonly Row[], whom: string, stage: string, decision: string): Placed | undefined =>
  placed(rows, (r) => text(r.applies_to) === whom && text(r.stage) === stage && text(r.decision) === decision)[0];

/** The rows with a value of exactly this name's; of a list all of `name/...`. */
export const valueRows = (rows: readonly Row[], whom: string, decision: string, ask: Pick<Asked, 'name' | 'many'>): Placed[] =>
  placed(rows, (r) => text(r.applies_to) === whom && text(r.decision) === decision
    && (ask.many ? text(r.name).startsWith(`${ask.name}/`) : text(r.name) === ask.name));

/** Choose a rule: the row's cell, or a new row. `like`: the type's row, whose switch and order an actor's own row starts from. */
export function chooseRule(rows: readonly Row[], whom: string, stage: string, decision: string, rule: string, like: Row = {}): SheetEditOp[] {
  const own = ruleRow(rows, whom, stage, decision);
  return own ? setCell(own.at, 'rule', rule) : newRow({ applies_to: whom, stage, decision, rule, active: like.active, order: like.order });
}

/** Switch a rule on or off. An actor without a row of its own gets one, so that its type's stays as it is for the others. */
export function switchRule(rows: readonly Row[], whom: string, stage: string, decision: string, on: boolean, like?: Row): SheetEditOp[] {
  const own = ruleRow(rows, whom, stage, decision);
  if (own) return setCell(own.at, 'active', on ? 'yes' : 'no');
  return like ? newRow({ applies_to: whom, stage, decision, rule: like.rule, active: on ? 'yes' : 'no', order: like.order }) : [];
}

/** State a value: of a list one more, under the first number that is free. */
export function addValue(rows: readonly Row[], whom: string, decision: string, ask: Pick<Asked, 'name' | 'many'>, value: number, unit: string): SheetEditOp[] {
  const taken = valueRows(rows, whom, decision, ask).map((p) => text(p.row.name));
  let k = 1;
  while (taken.includes(`${ask.name}/${k}`)) k += 1;
  return newRow({ applies_to: whom, decision, name: ask.many ? `${ask.name}/${k}` : ask.name, value, unit });
}
