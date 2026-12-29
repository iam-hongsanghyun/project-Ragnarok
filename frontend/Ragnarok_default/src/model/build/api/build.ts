/**
 * Build helpers served by the backend, the same code the MCP tools run: spatial snap and the sector-coupling conversion
 * templates. Stateless from the browser's side: it sends the rows it holds and gets the result back; nothing here writes the session.
 */
import { modelForPlants } from 'app/composites/api';
import { API_BASE } from 'app/constants';
import type { GridRow, WorkbookModel } from 'app/types';
import { postJson, readJson } from 'app/utils/postJson';
import type { WorkbookFragment } from 'app/workbook/mergeFragment';
import type { SnapResult } from 'model/build/logic/snap';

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
  /** What one MW of capacity and of `capitalCost` is counted by: the electricity a gas plant makes, or what goes into the conversion. */
  capacityBasis: 'electricity' | 'input';
  /** Set when the template becomes a composite plant of this type. */
  plantType?: string;
  lifetime?: number;
  fuelCost?: number;
  co2?: number;
  marginalCost?: number;
  fomPct?: number;
}

export interface ConversionList {
  items: ConversionTemplate[];
  total: number;
}

export async function fetchConversionTemplates(): Promise<ConversionList> {
  return readJson<ConversionList>(await fetch(`${API_BASE}/api/build/conversions`));
}

export type ConversionNumber = 'efficiency' | 'efficiency2' | 'capitalCost' | 'lifetime' | 'fuelCost' | 'co2' | 'marginalCost' | 'fomPct';

/** `anchorBus` is optional: the backend then picks the default electricity bus of `model`.
 *  `discountRate` is written to an extendable row as PyPSA's `discount_rate` (Settings -> Discount rate). */
export interface ConversionOptions { anchorBus?: string; name?: string; pNom: number; extendable: boolean; discountRate?: number;
  /** Numbers to use in the place of the template's. */
  values?: Partial<Record<ConversionNumber, number>>;
  /** `{carrier: bus}`; without one the first bus of the carrier, or a new one. */
  carrierBuses?: Record<string, string>;
}

export interface ConversionBuild { fragment: WorkbookFragment; anchorBus: string; warnings?: string[] }

/** The fragment adding one conversion technology to `model` (only the sheets the composite builder reads are sent). */
export async function buildConversion(
  templateId: string,
  options: ConversionOptions,
  model: WorkbookModel,
): Promise<ConversionBuild> {
  return postJson<ConversionBuild>('/api/build/conversion', {
    templateId, anchorBus: options.anchorBus || undefined, name: options.name, pNom: options.pNom,
    extendable: options.extendable, discountRate: options.discountRate, values: options.values ?? {}, carrierBuses: options.carrierBuses ?? {}, model: modelForPlants(model),
  });
}
