/** The sheets of the actor market as its cards read them, and a change of a cell or a row as an edit. Only the cells that change are touched. */
import type { SheetEditOp } from 'app/session/api/session';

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
