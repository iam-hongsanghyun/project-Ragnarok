/**
 * Build helpers served by the backend, the same code the MCP tools run: spatial snap and the sector-coupling conversion
 * templates. Stateless from the browser's side: it sends the rows it holds and gets the result back; nothing here writes the session.
 */
import { API_BASE } from 'lib/constants';
import type { GridRow, WorkbookModel } from 'lib/types';
import { postJson, readJson } from 'lib/utils/postJson';
import type { WorkbookFragment } from 'features/model/importers/api/databases';
import type { SnapResult } from 'features/model/forge/logic/snap';

export type SnapResponse = SnapResult;

/** Snap `rows` to the nearest of `busRows` within `bufferKm` (x = lon, y = lat). */
export const snapRows = (rows: GridRow[], busRows: GridRow[], bufferKm: number) =>
  postJson<SnapResponse>('/api/forge/snap', { rows, targetRows: busRows, bufferKm });

/** One endpoint of a conversion template (`role: 'power'` binds to the anchor bus). */
export interface ConversionEndpoint { role: 'power' | 'carrier'; carrier?: string; fuel?: boolean }

export interface ConversionTemplate {
  id: string;
  label: string;
  description: string;
  linkCarrier: string;
  input: ConversionEndpoint;
  output: ConversionEndpoint;
  output2?: ConversionEndpoint;
  efficiency: number;
  efficiency2?: number;
  capitalCost: number;
  lifetime?: number;
  fuelCost?: number;
  co2?: number;
}

export interface ConversionList {
  items: ConversionTemplate[];
  total: number;
}

export async function fetchConversionTemplates(): Promise<ConversionList> {
  return readJson<ConversionList>(await fetch(`${API_BASE}/api/build/conversions`));
}

/** `anchorBus` is optional: the backend then picks the default electricity bus of `model`.
 *  `discountRate` is written to an extendable row as PyPSA's `discount_rate` (Settings -> Discount rate). */
export interface ConversionOptions { anchorBus?: string; name?: string; pNom: number; extendable: boolean; discountRate?: number }

export interface ConversionBuild { fragment: WorkbookFragment; anchorBus: string }

/** The fragment adding one conversion technology to `model` (only buses, carriers,
 *  generators, links and the snapshots - which give the horizon `fom_cost` is written for - are read,
 *  so only those sheets are sent). */
export async function buildConversion(
  templateId: string,
  options: ConversionOptions,
  model: WorkbookModel,
): Promise<ConversionBuild> {
  const m = model as unknown as Record<string, unknown>;
  const subset = Object.fromEntries(['buses', 'carriers', 'generators', 'links', 'snapshots'].map((s) => [s, m[s] ?? []]));
  return postJson<ConversionBuild>('/api/build/conversion', {
    templateId, anchorBus: options.anchorBus || undefined, name: options.name, pNom: options.pNom,
    extendable: options.extendable, discountRate: options.discountRate, model: subset,
  });
}
