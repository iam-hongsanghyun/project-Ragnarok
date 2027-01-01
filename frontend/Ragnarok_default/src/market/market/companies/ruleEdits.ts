/**
 * A choice of a company's rule as edits of its sheets. Rows and columns that are not named stay.
 * The MCP tools make the same edits on the server (backend/market/market/rules/rules_edit.py).
 */
import { newRow, placed, setCell, text, type Placed, type Row } from 'app/market_cards/sheetRows';
import type { SheetEditOp } from 'app/session/api/session';
import type { Asked } from './rulesApi';

const YES = ['true', 'yes', '1', '1.0'];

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
