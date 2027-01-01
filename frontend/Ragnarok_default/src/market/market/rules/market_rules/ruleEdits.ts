/**
 * A choice of a rule as edits of its sheet. Only the cells that change are touched: rows and columns that are not named stay.
 * The MCP tools make the same edits on the server (backend/market/market/rules/market_edit.py, rules_edit.py).
 */
import type { SheetEditOp } from 'app/session/api/session';
import { newRow, numberOf, text } from 'app/market_cards/sheetRows';
import type { MarketName } from './api';

export const RESERVE = 'reserve.';
const YES = ['true', 'yes', '1', '1.0'];
const NO = ['false', 'no', '0', '0.0'];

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
