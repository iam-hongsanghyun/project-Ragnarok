/** Contracts, PPAs that may be signed and the RPS: `/api/market/contracts` (backend/app/market/market_contracts/routes.py). Columns, choices and every edit come from there; nothing is written there. */
import { DEFAULT_SESSION_ID, type SheetEditOp } from 'features/core/session/api/session';
import { API_BASE } from 'lib/constants';
import type { Row } from '../market_rules/ruleEdits';

/** A column (backend/app/market/market_contracts/sheets.json). */
export interface Field {
  name: string;
  title: string;
  kind: 'text' | 'number' | 'year' | 'choice' | 'name' | 'names' | 'list';
  unit: string;
  about: string;
  /** A row needs it. */
  need: boolean;
  /** When else it is needed. */
  when?: string;
  /** What holds when it is blank. */
  unstated?: string;
  choices?: { value: string; about: string }[];
  /** The list of `Contracts.names` it is taken from. */
  from?: string;
  /** Only for rows of this `kind`. */
  of?: string;
}
export type SheetId = 'contracts' | 'tariffs' | 'offers' | 'obligations' | 'certificates';
/** `row`: its number in the sheet, from 1. `wrong`: what does not fit or is missing. */
export interface SheetRow { row: number; values: Record<string, unknown>; wrong: string[] }
export interface Sheet { id: SheetId; sheet: string; title: string; about: string; key: string[]; fields: Field[]; rows: SheetRow[] }
export interface Contracts {
  year: number | null;
  names: Record<string, string[]>;
  rules: { name: string; about: string; stated: { value: unknown; from_date: unknown }[] }[];
  problems: string[];
  sheets: Sheet[];
}

/** Prices in currency/MWh. `from_need`: the other way of selling loses money, so it is the price the project needs. */
export interface Lowest { price: number; from_need: boolean; market_price: number }
export interface Highest { price: number; tariff: number; grid_charge: number; other_charge: number; renewable_value: number; received: number }
export interface Pair {
  offer: string; seller: string; buyer: string; plant: string;
  mw: number; mwh: number;
  lowest: Lowest | null;
  highest: Highest | null;
  why: string;
  missing: boolean;
  notes: string[];
  fits: boolean;
  gain: number;
}
export interface Signed { contract: Row; lowest: number; highest: number; mwh: number; gain: number }
export interface Partners { year: number; policy: string; pairs: Pair[]; signed: Signed[]; missing: string[]; why_none: string | null }

export type Sheets = Record<string, readonly Row[]>;
export type Kind = 'state' | 'remove' | 'sign';
export interface Plan { sheet: string; ops: SheetEditOp[]; notes: string[] }

async function ask<T>(path: string, body: Record<string, unknown>): Promise<T> {
  const resp = await fetch(`${API_BASE}/api/market/contracts${path}`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ sessionId: DEFAULT_SESSION_ID, ...body }),
  });
  if (resp.ok) return resp.json() as Promise<T>;
  let detail: unknown = resp.statusText;
  try { detail = (await resp.json())?.detail ?? detail; } catch { /* no JSON body */ }
  throw new Error(typeof detail === 'string' ? detail : JSON.stringify(detail));
}

/** The sheets as they are here: an edit may still be on its way to the session. */
export const getContracts = (sheets: Sheets, year: number | null) => ask<Contracts>('', { sheets, year });
/** A choice as edits of its sheet, the same that the MCP tools make. */
export const planContract = (sheets: Sheets, kind: Kind, choice: Record<string, unknown>) => ask<Plan>('/plan', { sheets, kind, choice });
/** Who would sign with whom. It needs the series too, so it reads the session: call it when every edit is there. */
export const findPartners = (year: number | null, policy: string) => ask<Partners>('/partners', { year, policy });
