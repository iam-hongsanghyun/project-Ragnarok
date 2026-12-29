/**
 * Physical Risk — shared TS types.
 *
 * Mirrors the backend contract byte-for-byte (`backend/results/analysis/climate_risk/
 * entities.py` + `backend/results/analysis/climate_risk/routes.py`). Field names and
 * casing MUST match the Python Pydantic models exactly (FastAPI serialises
 * them camelCase-as-written, not snake_case) — do not rename on this side.
 */

import type { FreqCurve } from 'app/charts/options';

export type AssetKind = 'generator' | 'storage' | 'store' | 'link' | 'line' | 'transformer';

export interface Asset {
  id: string;
  name: string;
  kind: AssetKind;
  lat: number;
  lon: number;
  value: number;
  vulnerabilityClass: string;
  carrier: string;
  sector?: string;
  /** ISO3 country of its suppliers; null = the scenario's. */
  supplierCountry?: string | null;
  annualEmissionsTco2e?: number | null;
}

export interface Portfolio {
  sessionId: string;
  /** ISO code of the project's currency, written by the server. */
  currency: string;
  assets: Asset[];
  /** How the assets were read from the model: values, units left out. */
  notes?: string[];
}

export type RunStatus = 'queued' | 'running' | 'done' | 'error';

export interface AssetImpact {
  assetId: string;
  eai: number;
}

export interface PhysicalRunResult {
  peril: string;
  perAsset: AssetImpact[];
  /** Null when the peril was not modelled (see `detail`): unknown damage, not zero. */
  aaiAgg: number | null;
  freqCurve: FreqCurve;
  deltaPct: number | null;
  detail?: string | null;
  /** The hazard data used, and what stood in for what was asked. */
  note?: string | null;
}

export interface PhysicalRunOutput {
  currency: string;
  perils: PhysicalRunResult[];
  detail?: string | null;
}

export interface Scenario {
  rcp: string;
  horizon: number | null;
}

export interface Run {
  id: string;
  status: RunStatus;
  result?: PhysicalRunOutput | null;
  error?: string | null;
}

export interface LibraryEntry {
  id: string;
  label: string;
}

export interface Libraries {
  perils: LibraryEntry[];
  vulnerabilityClasses: LibraryEntry[];
  scenarios?: { climate: LibraryEntry[] };
}

/**
 * Standard prop set passed by PhysicalRiskView to EVERY sub-tab section, so
 * porting a section never requires touching the view's plumbing. Sections
 * that don't need a prop simply ignore it.
 */
export interface PhysicalRiskSectionProps {
  portfolio: Portfolio | null;
  onPortfolioChange: (portfolio: Portfolio | null) => void;
  libraries: Libraries | null;
  /** Latest physical run (any kind routed through the view's poller). */
  run: Run | null;
  /** Symbol of the project's currency. */
  currencySymbol: string;
}

/** What stands before an amount of a stored result: the project's symbol; the result's own code when it was made in another currency. */
export function resultSymbol(result: { currency: string } | null | undefined, portfolio: Portfolio | null, currencySymbol: string): string {
  return result && portfolio && result.currency !== portfolio.currency ? `${result.currency} ` : currencySymbol;
}
