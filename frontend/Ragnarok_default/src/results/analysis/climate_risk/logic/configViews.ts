/**
 * Physical Risk — Scenarios / Vulnerability / Method sub-tabs: extended library
 * types and API helpers not carried by the (Phase-0) `Libraries` type in
 * `results/analysis/climate_risk/logic/types`.
 *
 * `GET /api/physical-risk/libraries` actually returns a much richer payload
 * than that type declares (see `backend/results/analysis/climate_risk/libraries/__init__.py
 * ::libraries_payload`) — perils, scenarios, sectors, vulnerabilityClasses,
 * impactFunctions, ngfsScenarios, financeChannels, dataSources. Rather than
 * touching the shared `types.ts` (out of scope / owned by another agent), this
 * module defines the fuller shape locally and fetches it directly. Field names
 * mirror the backend's camelCase payload byte-for-byte — do not rename.
 *
 * Also carries the `ScenarioConfig` / `VulnerabilityOverride` portfolio-scenario
 * shapes from `backend/results/analysis/climate_risk/entities.py` (the checked-in
 * `Portfolio` type only has `sessionId` + `assets`; the live Portfolio also
 * carries a `scenario` field) and the `/report` bundle shape.
 */
import { API_BASE } from 'app/constants';
import { ReportKind } from './runStatus';
import { SESSION_HEADER } from 'app/session/api/session';
import { Portfolio } from './types';

// ── scenario config (backend/results/analysis/climate_risk/entities.py::ScenarioConfig) ──

export interface VulnerabilityOverride {
  /** Name of a class of the user's own. */
  label?: string | null;
  tcVHalf?: number | null;
  wfMaxMdd?: number | null;
  floodMdr?: number[] | null;
  eqMdr?: number[] | null;
}

export interface FinancialProfile {
  capex?: number | null;
  annualEbitda?: number | null;
  horizonYears?: number | null;
  debtFraction?: number | null;
  debtTenorYears?: number | null;
  riskFreeRate?: number | null;
  baselineSpreadBps?: number | null;
  baselineEquityRate?: number | null;
  ratingMethod?: string | null;
  ratingMethods?: string[] | null;
  financialModel?: string | null;
  capacityMw?: number | null;
  powerPrice?: number | null;
  capacityFactor?: number | null;
  plantFuel?: string | null;
  fixedOpex?: number | null;
  opexPerMwh?: number | null;
  dispatchPenalty?: number | null;
  outageRate?: number | null;
  capacityDerate?: number | null;
  efficiencyLoss?: number | null;
  taxRate?: number | null;
  depreciationYears?: number | null;
  ebitdaGrowth?: number | null;
  repayment?: 'annuity' | 'equal' | null;
  ratingSpreads?: Record<string, number> | null;
  customRatingThresholds?: { dscrMin: number; rating: string }[] | null;
  /** DSCR-to-rating grids the premium is computed with, by id. */
  ratingGrids?: Record<string, { label: string; source?: string; thresholds: { dscrMin: number; rating: string }[] }> | null;
}

/** Damage by intensity of a peril of the hazard catalog; the damage is a share of the class's largest one. */
export interface DamageCurve {
  intensity: number[];
  damage: number[];
}

/** Options of the CLIMADA worker (backend `HazardOptions`); an empty one leaves it to the worker. */
export interface HazardOptions {
  returnPeriods?: number[] | null;
  tcFutureMethod?: string | null;
  tcRefYear?: number | null;
  rfScenario?: string | null;
  rfYearRange?: string | null;
  windstormImpf?: string | null;
  windstormGcm?: string | null;
  seaLevelRiseM?: number | null;
  lineResolutionDeg?: number | null;
  linePoints?: number | null;
  exposureRange?: number | null;
  vulnerabilityRange?: number | null;
  frequencyRange?: number | null;
  nSamples?: number | null;
  calibrationMaxVHalf?: number | null;
  wfSteepness?: number | null;
  wfMidpointK?: number | null;
}

export interface ScenarioConfig {
  perils: string[];
  climate: string;
  transition: string;
  horizonYear: number | null;
  anchorYears: number[];
  /** null = the rate of the project settings. */
  discountRate: number | null;
  sector: string;
  vulnerabilityOverrides: Record<string, VulnerabilityOverride>;
  financialProfile?: FinancialProfile | null;
  /** Units of the project's currency for one USD of the carbon prices and sector factors. */
  usdRate?: number | null;
  /** Carbon-price path: year -> project currency per tCO2. */
  carbonPrices?: Record<string, number> | null;
  /** Emission factors: sector id -> tCO2e per million of the project's currency. */
  sectorFactors?: Record<string, number> | null;
  transitionFromYear?: number | null;
  transitionToYear?: number | null;
  hazard?: HazardOptions | null;
  catalogCurves?: Record<string, DamageCurve>;
  /** ISO3 country of the suppliers of every asset without its own. */
  supplierCountry?: string | null;
  mriotType?: string | null;
  mriotYear?: number | null;
}

/** The live Portfolio document — a superset of the checked-in `Portfolio` type. */
export interface FullPortfolio extends Portfolio {
  scenario: ScenarioConfig;
}

// ── libraries payload (backend/results/analysis/climate_risk/libraries/__init__.py) ──────

export interface PerilLibraryEntry {
  id: string;
  label: string;
  engineHazardType: string;
  futureSource?: string;
  supportedMvp?: boolean;
  historicalOnly?: boolean;
  coverage?: string;
  reason?: string;
  requiresIngest?: boolean;
  requiresDem?: boolean;
  resultKind?: string;
  workerGated?: boolean;
}

export interface ClimateScenarioEntry {
  id: string;
  label: string;
  warmingC?: number;
}

export interface TransitionScenarioEntry {
  id: string;
  label: string;
  ngfsFamily?: string;
  peakWarmingC?: number;
}

export interface ScenariosLibrary {
  climate: ClimateScenarioEntry[];
  transition: TransitionScenarioEntry[];
  anchorYears: number[];
}

export interface SectorEntry {
  id: string;
  label: string;
  defaultVulnerabilityClass: string;
  emissionIntensityTco2ePerMusd: number;
}

export interface VulnerabilityClassEntry {
  id: string;
  label: string;
  group: 'building' | 'energy';
  tcVHalf: number;
  wfMaxMdd: number;
  floodMdr: number[];
  eqMdr: number[];
}

export interface ImpfPresetEntry {
  id: string;
  peril: 'tc' | 'flood' | 'eq';
  label: string;
  tcVHalf?: number;
  floodMdr?: number[];
  eqMdr?: number[];
  source?: string;
}

export interface ImpactFunctionsLibrary {
  floodDepthM: number[];
  eqMmi: number[];
  presets: ImpfPresetEntry[];
}

export interface NgfsScenarioEntry {
  id: string;
  label: string;
  prices: Record<string, number>;
}

export interface NgfsScenariosLibrary {
  units: string;
  model: string;
  source: string;
  scenarios: NgfsScenarioEntry[];
}

export interface DataSourceEntry {
  id: string;
  category: string;
  name: string;
  url: string;
  access: string;
  license: string;
  for: string;
}

export interface DataSourcesLibrary {
  categories: { id: string; label: string; note?: string }[];
  sources: DataSourceEntry[];
}

/** One DSCR-to-rating methodology, as vendored in `finance_reference.json::rating_methods`. */
export interface RatingMethodEntry {
  label: string;
  short?: string;
  code?: string;
  source?: string;
  note?: string;
  thresholds: { dscrMin: number; rating: string }[];
}

/** The finance reference framework nested at `financeChannels.reference` (rating grids, spreads,
 * financing defaults) — id-keyed dicts (`ratingMethods`) keep their ids verbatim. Other
 * `financeChannels` fields (generation defaults, channel magnitudes) stay untyped here since
 * only the rating-methods catalog is consumed on this side. */
export interface FinanceChannelsLibrary {
  reference: {
    defaultRatingMethod?: string;
    ratingMethods?: Record<string, RatingMethodEntry>;
    [key: string]: unknown;
  };
  generationDefaults?: { capacityFactorByFuel?: Record<string, unknown> };
  [key: string]: unknown;
}

/** The full `GET /api/physical-risk/libraries` payload (superset of `Libraries`). */
export interface FullLibraries {
  perils: PerilLibraryEntry[];
  scenarios: ScenariosLibrary;
  sectors: SectorEntry[];
  vulnerabilityClasses: VulnerabilityClassEntry[];
  impactFunctions: ImpactFunctionsLibrary;
  ngfsScenarios: NgfsScenariosLibrary;
  financeChannels: FinanceChannelsLibrary;
  dataSources: DataSourcesLibrary;
  /** Curves of the catalog perils, with the unit of the intensity. */
  hazardCurves?: { catalog: Record<string, DamageCurve & { unit: string }> };
}

async function asJson<T>(resp: Response): Promise<T> {
  if (!resp.ok) {
    let detail = `HTTP ${resp.status}`;
    try {
      const body = await resp.json();
      detail = (body && (body.detail as string)) || detail;
    } catch {
      /* non-JSON error body */
    }
    throw new Error(detail);
  }
  return (await resp.json()) as T;
}

/** The full methodology libraries payload (perils, scenarios, sectors, impact functions, ...). */
export async function getFullLibraries(): Promise<FullLibraries> {
  const resp = await fetch(`${API_BASE}/api/physical-risk/libraries`);
  return asJson<FullLibraries>(resp);
}

/** Replace the stored portfolio for a session (full-document sync, same as `saveSession`). */
export async function saveFullSession(
  sessionId: string,
  portfolio: FullPortfolio,
): Promise<FullPortfolio> {
  const resp = await fetch(`${API_BASE}/api/physical-risk/session/${encodeURIComponent(sessionId)}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json', ...SESSION_HEADER },
    body: JSON.stringify(portfolio),
  });
  return asJson<FullPortfolio>(resp);
}

/** Write one library's values into the portfolio's inputs. The portfolio is saved first, so an edit still waiting is not lost. */
export async function loadLibrary(
  portfolio: FullPortfolio,
  body: { library: string; item?: string; classes?: string[] },
): Promise<FullPortfolio> {
  await saveFullSession(portfolio.sessionId, portfolio);
  const resp = await fetch(`${API_BASE}/api/physical-risk/session/${encodeURIComponent(portfolio.sessionId)}/load-library`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', ...SESSION_HEADER },
    body: JSON.stringify(body),
  });
  return asJson<FullPortfolio>(resp);
}

// ── report bundle (GET /api/physical-risk/session/{sid}/report) ──────────────

export interface ReportSummary {
  assetCount: number;
  totalValue: number;
  currency: string;
}

export interface TransitionAssetCarbon {
  assetId: string;
  name: string;
  emissionsTco2e: number;
  emissionsSource: string;
  annualCostByYear: Record<string, number>;
  npv: number;
}

export interface TransitionReport {
  scenario: string;
  discountRate: number;
  baseYear: number;
  years: number[];
  totalCostByYear: number[];
  totalNpv: number;
  perAsset: TransitionAssetCarbon[];
  method: string;
  detail?: string | null;
}

export interface FinanceOutcome {
  npv: number;
  irr: number | null;
  minDscr: number;
  rating: string;
  spreadBps: number;
  wacc: number;
}

export interface FinanceAssessment {
  baseline: FinanceOutcome;
  stressed: FinanceOutcome;
  annualClimateLoss: number;
  npvLoss: number;
  npvLossPctCapex: number;
  crpBps: number;
  downgrade: boolean;
}

export interface FinanceReport {
  currency: string;
  totalPhysicalAai: number;
  transitionAnnualCost: number;
  ratingMethod: string;
  ratingMethodLabel: string;
  financialModel?: string | null;
  portfolio: FinanceAssessment;
  detail?: string | null;
}

export interface ReportBundle {
  sessionId: string;
  generatedAt: string;
  portfolio: FullPortfolio;
  summary: ReportSummary;
  results: Record<string, unknown>;
  /** Why the latest run of a kind has no result, per kind. */
  errors: Partial<Record<ReportKind, string>>;
  transition: TransitionReport | null;
  /** Why `transition` is null. */
  transitionDetail: string | null;
  finance: FinanceReport | null;
  /** Why `finance` is null. */
  financeDetail: string | null;
}

/** The compact session report: portfolio + latest results per run kind + transition/finance. */
export async function getReport(sessionId: string): Promise<ReportBundle> {
  const resp = await fetch(
    `${API_BASE}/api/physical-risk/session/${encodeURIComponent(sessionId)}/report`,
  );
  return asJson<ReportBundle>(resp);
}
