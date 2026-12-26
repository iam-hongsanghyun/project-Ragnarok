/**
 * Pure logic for the Guided Model-Builder Wizard (W1).
 *
 * Zero React/DOM imports: state defaults, question presets, provenance tracking
 * (`wizard-default` vs `user-edited`), validation, and run-plan generation
 * targeting existing backend bootstrap endpoints (`/api/import/starter-packs`
 * and `/api/import/location-model/{iso3}`).
 */
import type { CustomConstraint, PathwayConfig } from 'app/types';

export type WizardStepId =
  | 'region'
  | 'question'
  | 'horizon'
  | 'scope'
  | 'policy'
  | 'review';

export interface WizardStepDef {
  id: WizardStepId;
  number: number;
  title: string;
  shortTitle: string;
  description: string;
}

export type WizardQuestionId =
  | 'dispatch'
  | 'expansion'
  | 'decarbonisation'
  | 'storage'
  | 'pathway';

export type WizardHorizonId = 'week' | 'month' | 'year';
export type WizardWeightHours = 1 | 3 | 4;
export type WizardTechnologyId = 'solar' | 'wind' | 'battery' | 'thermal' | 'transmission';
export type WizardRenewableCarrier = 'solar' | 'wind';
export type WizardProvenanceSource = 'wizard-default' | 'user-edited';

export type WizardFieldKey =
  | 'iso3'
  | 'year'
  | 'question'
  | 'horizon'
  | 'snapshotWeight'
  | 'technologies'
  | 'carbonPrice'
  | 'discountRatePct'
  | 'co2Cap'
  | 'renewableFloor'
  | 'loadShedding';

export interface WizardCountryOption {
  iso3: string;
  name: string;
  regionHint: string;
}

export interface WizardStarterPackSummary {
  iso3: string;
  year: number | string;
  label?: string;
  description?: string;
}

export interface WizardQuestionOption {
  id: WizardQuestionId;
  title: string;
  summary: string;
  defaultsHint: string;
}

export interface WizardHorizonOption {
  id: WizardHorizonId;
  label: string;
  hours: number;
  detail: string;
}

export interface WizardTechnologyOption {
  id: WizardTechnologyId;
  label: string;
  category: 'generation' | 'storage' | 'network';
  description: string;
}

export interface WizardState {
  iso3: string;
  year: number;
  question: WizardQuestionId;
  horizon: WizardHorizonId;
  snapshotWeight: WizardWeightHours;
  technologies: WizardTechnologyId[];
  carbonPrice: number;
  discountRatePct: number;
  co2CapEnabled: boolean;
  co2CapValue: number;
  renewableFloorEnabled: boolean;
  renewableFloorPct: number;
  renewableFloorCarrier: WizardRenewableCarrier;
  enableLoadShedding: boolean;
  loadSheddingCost: number;
}

export interface WizardProvenanceEntry {
  key: WizardFieldKey;
  step: number;
  label: string;
  displayValue: string;
  source: WizardProvenanceSource;
  note?: string;
}

export interface WizardRunControlsPatch {
  snapshotStart: number;
  snapshotEnd: number;
  snapshotWeight: WizardWeightHours;
  carbonPrice: number | null;
  discountRate: number;
  enableLoadShedding: boolean;
  loadSheddingCost: number;
  constraints: CustomConstraint[];
  pathwayConfig: PathwayConfig;
  forceLp: boolean;
  technologyFocus: WizardTechnologyId[];
  includeTransmission: boolean;
}

export interface WizardRunPlan {
  apiPath: string;
  payload: { secrets: Record<string, string> };
  sourceKind: 'starter-pack' | 'location-model';
  sourceLabel: string;
  runControlsPatch: WizardRunControlsPatch;
  summaryChips: string[];
}

export const WIZARD_STEPS: readonly WizardStepDef[] = [
  {
    id: 'region',
    number: 1,
    title: 'Region & Year',
    shortTitle: 'Region',
    description: 'Pick a country starter pack or enter any 3-letter ISO3 code to assemble a runnable open-data network.',
  },
  {
    id: 'question',
    number: 2,
    title: 'Modelling Question',
    shortTitle: 'Question',
    description: 'Choose the main question you want to answer — Ragnarok sets sensible horizon, policy, and solver defaults.',
  },
  {
    id: 'horizon',
    number: 3,
    title: 'Time Horizon & Resolution',
    shortTitle: 'Horizon',
    description: 'Balance solve speed against seasonal and hourly detail. Shorter windows are great for quick checks.',
  },
  {
    id: 'scope',
    number: 4,
    title: 'Scope & Technology Focus',
    shortTitle: 'Scope',
    description: 'Highlight which generation, storage, and grid technologies matter for this study.',
  },
  {
    id: 'policy',
    number: 5,
    title: 'Policy & Economics Defaults',
    shortTitle: 'Policy',
    description: 'Adjust carbon pricing, WACC / discount rate, optional policy caps, and the unserved-energy backstop.',
  },
  {
    id: 'review',
    number: 6,
    title: 'Review & Provenance Summary',
    shortTitle: 'Review',
    description: 'Inspect every setting — clearly tagged as Wizard default or User edited — before building your runnable model.',
  },
];

export const WIZARD_COUNTRIES: readonly WizardCountryOption[] = [
  { iso3: 'KOR', name: 'South Korea', regionHint: 'East Asia · 60 Hz' },
  { iso3: 'DEU', name: 'Germany', regionHint: 'Central Europe · 50 Hz' },
  { iso3: 'AUS', name: 'Australia', regionHint: 'Oceania · NEM / WEM' },
  { iso3: 'USA', name: 'United States', regionHint: 'North America · 60 Hz' },
  { iso3: 'GBR', name: 'United Kingdom', regionHint: 'Europe · Great Britain' },
  { iso3: 'JPN', name: 'Japan', regionHint: 'East Asia · 50/60 Hz' },
  { iso3: 'FRA', name: 'France', regionHint: 'Western Europe · 50 Hz' },
];

export const WIZARD_QUESTIONS: readonly WizardQuestionOption[] = [
  {
    id: 'dispatch',
    title: 'Economic dispatch & prices',
    summary: 'Simulate short-run marginal cost dispatch, hourly electricity prices, and fuel burn for the existing fleet.',
    defaultsHint: '1 week (1h) · $0/t CO₂ · WACC 7%',
  },
  {
    id: 'expansion',
    title: 'Capacity expansion & renewables',
    summary: 'Find the least-cost buildout of solar, wind, and firming capacity to meet electricity demand.',
    defaultsHint: '1 month (3h) · $40/t CO₂ · 40% solar floor',
  },
  {
    id: 'decarbonisation',
    title: 'Decarbonisation / CO₂ cap',
    summary: 'Test emissions-intensity limits and strong carbon pricing to evaluate low-carbon compliance pathways.',
    defaultsHint: 'Full year (4h) · $100/t CO₂ · 0.20 tCO₂/MWh cap',
  },
  {
    id: 'storage',
    title: 'Battery / storage arbitrage',
    summary: 'Keep hourly 1h resolution to capture intra-day charging, peak shaving, and renewable curtailment.',
    defaultsHint: '1 week (1h) · $25/t CO₂ · BESS focus',
  },
  {
    id: 'pathway',
    title: 'Multi-year pathway',
    summary: 'Configure a multi-period investment trajectory (2025 → 2030 → 2040) with inter-period discounting.',
    defaultsHint: '1 month (4h) · Pathway 2025/2030/2040 · $75/t CO₂',
  },
];

export const WIZARD_HORIZONS: readonly WizardHorizonOption[] = [
  { id: 'week', label: '1 week (168h, fast check)', hours: 168, detail: 'Quick verification and rapid iteration.' },
  { id: 'month', label: '1 month (720h)', hours: 720, detail: 'Captures multi-week weather and demand swings.' },
  { id: 'year', label: 'Full year (8760h)', hours: 8760, detail: 'Full seasonal coverage for investment and CO₂ targets.' },
];

export const WIZARD_WEIGHTINGS: readonly { hours: WizardWeightHours; label: string; detail: string }[] = [
  { hours: 1, label: '1h (hourly)', detail: 'Highest fidelity for storage cycling & ramping.' },
  { hours: 3, label: '3h blocks', detail: '3× faster solves while preserving diurnal shape.' },
  { hours: 4, label: '4h blocks', detail: 'Fast full-year and multi-period screening.' },
];

export const WIZARD_TECHNOLOGIES: readonly WizardTechnologyOption[] = [
  { id: 'solar', label: 'Solar PV', category: 'generation', description: 'Utility & distributed solar profiles' },
  { id: 'wind', label: 'Wind', category: 'generation', description: 'Onshore & offshore wind generation' },
  { id: 'battery', label: 'Battery storage', category: 'storage', description: 'Short-duration BESS arbitrage & firming' },
  { id: 'thermal', label: 'Gas & thermal', category: 'generation', description: 'Dispatchable gas, coal, and baseload fleet' },
  { id: 'transmission', label: 'Transmission', category: 'network', description: 'High-voltage lines and grid bottlenecks' },
];

interface QuestionPresetFields {
  horizon: WizardHorizonId;
  snapshotWeight: WizardWeightHours;
  technologies: WizardTechnologyId[];
  carbonPrice: number;
  discountRatePct: number;
  co2CapEnabled: boolean;
  co2CapValue: number;
  renewableFloorEnabled: boolean;
  renewableFloorPct: number;
  renewableFloorCarrier: WizardRenewableCarrier;
  enableLoadShedding: boolean;
  loadSheddingCost: number;
  forceLp: boolean;
}

const DEFAULT_ISO3 = 'KOR';
const DEFAULT_YEAR = 2024;
const DEFAULT_QUESTION: WizardQuestionId = 'dispatch';

const QUESTION_PRESETS: Record<WizardQuestionId, QuestionPresetFields> = {
  dispatch: {
    horizon: 'week',
    snapshotWeight: 1,
    technologies: ['solar', 'wind', 'battery', 'thermal', 'transmission'],
    carbonPrice: 0,
    discountRatePct: 7,
    co2CapEnabled: false,
    co2CapValue: 0.25,
    renewableFloorEnabled: false,
    renewableFloorPct: 35,
    renewableFloorCarrier: 'solar',
    enableLoadShedding: true,
    loadSheddingCost: 1000,
    forceLp: false,
  },
  expansion: {
    horizon: 'month',
    snapshotWeight: 3,
    technologies: ['solar', 'wind', 'battery', 'thermal', 'transmission'],
    carbonPrice: 40,
    discountRatePct: 7,
    co2CapEnabled: false,
    co2CapValue: 0.25,
    renewableFloorEnabled: true,
    renewableFloorPct: 40,
    renewableFloorCarrier: 'solar',
    enableLoadShedding: true,
    loadSheddingCost: 2000,
    forceLp: true,
  },
  decarbonisation: {
    horizon: 'year',
    snapshotWeight: 4,
    technologies: ['solar', 'wind', 'battery', 'thermal', 'transmission'],
    carbonPrice: 100,
    discountRatePct: 6,
    co2CapEnabled: true,
    co2CapValue: 0.2,
    renewableFloorEnabled: false,
    renewableFloorPct: 50,
    renewableFloorCarrier: 'wind',
    enableLoadShedding: true,
    loadSheddingCost: 3000,
    forceLp: true,
  },
  storage: {
    horizon: 'week',
    snapshotWeight: 1,
    technologies: ['solar', 'wind', 'battery', 'thermal'],
    carbonPrice: 25,
    discountRatePct: 8,
    co2CapEnabled: false,
    co2CapValue: 0.25,
    renewableFloorEnabled: false,
    renewableFloorPct: 35,
    renewableFloorCarrier: 'solar',
    enableLoadShedding: true,
    loadSheddingCost: 1500,
    forceLp: false,
  },
  pathway: {
    horizon: 'month',
    snapshotWeight: 4,
    technologies: ['solar', 'wind', 'battery', 'thermal', 'transmission'],
    carbonPrice: 75,
    discountRatePct: 6.5,
    co2CapEnabled: true,
    co2CapValue: 0.15,
    renewableFloorEnabled: false,
    renewableFloorPct: 50,
    renewableFloorCarrier: 'solar',
    enableLoadShedding: true,
    loadSheddingCost: 2500,
    forceLp: true,
  },
};

const HORIZON_HOURS: Record<WizardHorizonId, number> = {
  week: 168,
  month: 720,
  year: 8760,
};

export function normalizeIso3(raw: string): string {
  return raw.replace(/[^a-zA-Z]/g, '').toUpperCase().slice(0, 3);
}

export function isValidIso3(raw: string): boolean {
  return /^[A-Z]{3}$/.test(normalizeIso3(raw));
}

export function isValidWizardYear(year: number): boolean {
  return Number.isInteger(year) && year >= 2015 && year <= 2050;
}

export function defaultWizardState(): WizardState {
  const preset = QUESTION_PRESETS[DEFAULT_QUESTION];
  return {
    iso3: DEFAULT_ISO3,
    year: DEFAULT_YEAR,
    question: DEFAULT_QUESTION,
    horizon: preset.horizon,
    snapshotWeight: preset.snapshotWeight,
    technologies: [...preset.technologies],
    carbonPrice: preset.carbonPrice,
    discountRatePct: preset.discountRatePct,
    co2CapEnabled: preset.co2CapEnabled,
    co2CapValue: preset.co2CapValue,
    renewableFloorEnabled: preset.renewableFloorEnabled,
    renewableFloorPct: preset.renewableFloorPct,
    renewableFloorCarrier: preset.renewableFloorCarrier,
    enableLoadShedding: preset.enableLoadShedding,
    loadSheddingCost: preset.loadSheddingCost,
  };
}

/**
 * Apply a modelling-question preset while keeping the user's chosen region & year.
 * Horizon, technology focus, and policy defaults update to the curated preset for
 * that question.
 */
export function applyQuestionPreset(state: WizardState, question: WizardQuestionId): WizardState {
  const preset = QUESTION_PRESETS[question];
  return {
    ...state,
    question,
    horizon: preset.horizon,
    snapshotWeight: preset.snapshotWeight,
    technologies: [...preset.technologies],
    carbonPrice: preset.carbonPrice,
    discountRatePct: preset.discountRatePct,
    co2CapEnabled: preset.co2CapEnabled,
    co2CapValue: preset.co2CapValue,
    renewableFloorEnabled: preset.renewableFloorEnabled,
    renewableFloorPct: preset.renewableFloorPct,
    renewableFloorCarrier: preset.renewableFloorCarrier,
    enableLoadShedding: preset.enableLoadShedding,
    loadSheddingCost: preset.loadSheddingCost,
  };
}

export function toggleWizardTechnology(state: WizardState, tech: WizardTechnologyId): WizardState {
  const exists = state.technologies.includes(tech);
  const next = exists
    ? state.technologies.filter((t) => t !== tech)
    : [...state.technologies, tech];
  return { ...state, technologies: next };
}

export function estimateSolvedSnapshots(
  horizon: WizardHorizonId,
  snapshotWeight: WizardWeightHours,
): number {
  return Math.max(1, Math.ceil(HORIZON_HOURS[horizon] / snapshotWeight));
}

export function findMatchingStarterPack(
  iso3: string,
  year: number,
  availablePacks: readonly WizardStarterPackSummary[],
): WizardStarterPackSummary | null {
  const code = normalizeIso3(iso3);
  if (!code) return null;
  return (
    availablePacks.find(
      (pack) => normalizeIso3(pack.iso3) === code && String(pack.year) === String(year),
    ) ?? null
  );
}

function sameTechnologySet(
  actual: readonly WizardTechnologyId[],
  baseline: readonly WizardTechnologyId[],
): boolean {
  if (actual.length !== baseline.length) return false;
  const set = new Set(baseline);
  return actual.every((item) => set.has(item));
}

function questionLabel(id: WizardQuestionId): string {
  return WIZARD_QUESTIONS.find((q) => q.id === id)?.title ?? id;
}

function horizonLabel(id: WizardHorizonId): string {
  return WIZARD_HORIZONS.find((h) => h.id === id)?.label ?? id;
}

function techLabel(id: WizardTechnologyId): string {
  return WIZARD_TECHNOLOGIES.find((t) => t.id === id)?.label ?? id;
}

/**
 * Compute transparent provenance for every wizard field:
 * - `'wizard-default'` when the value matches the wizard's initial default or
 *   the active modelling-question preset.
 * - `'user-edited'` when the user customized it away from that baseline.
 */
export function computeWizardProvenance(state: WizardState): WizardProvenanceEntry[] {
  const preset = QUESTION_PRESETS[state.question];
  const presetNote = `${questionLabel(state.question)} preset`;
  const iso3 = normalizeIso3(state.iso3) || state.iso3;

  const co2CapMatches =
    state.co2CapEnabled === preset.co2CapEnabled
    && (!state.co2CapEnabled || Math.abs(state.co2CapValue - preset.co2CapValue) < 1e-9);

  const reFloorMatches =
    state.renewableFloorEnabled === preset.renewableFloorEnabled
    && (
      !state.renewableFloorEnabled
      || (
        Math.abs(state.renewableFloorPct - preset.renewableFloorPct) < 1e-9
        && state.renewableFloorCarrier === preset.renewableFloorCarrier
      )
    );

  const loadShedMatches =
    state.enableLoadShedding === preset.enableLoadShedding
    && (!state.enableLoadShedding || Math.abs(state.loadSheddingCost - preset.loadSheddingCost) < 1e-9);

  return [
    {
      key: 'iso3',
      step: 1,
      label: 'Region (ISO3)',
      displayValue: iso3 || '—',
      source: iso3 === DEFAULT_ISO3 ? 'wizard-default' : 'user-edited',
    },
    {
      key: 'year',
      step: 1,
      label: 'Model year',
      displayValue: String(state.year),
      source: state.year === DEFAULT_YEAR ? 'wizard-default' : 'user-edited',
    },
    {
      key: 'question',
      step: 2,
      label: 'Modelling question',
      displayValue: questionLabel(state.question),
      source: state.question === DEFAULT_QUESTION ? 'wizard-default' : 'user-edited',
    },
    {
      key: 'horizon',
      step: 3,
      label: 'Time horizon',
      displayValue: horizonLabel(state.horizon),
      source: state.horizon === preset.horizon ? 'wizard-default' : 'user-edited',
      note: state.horizon === preset.horizon ? presetNote : undefined,
    },
    {
      key: 'snapshotWeight',
      step: 3,
      label: 'Time resolution',
      displayValue: `${state.snapshotWeight}h (~${estimateSolvedSnapshots(state.horizon, state.snapshotWeight)} snapshots)`,
      source: state.snapshotWeight === preset.snapshotWeight ? 'wizard-default' : 'user-edited',
      note: state.snapshotWeight === preset.snapshotWeight ? presetNote : undefined,
    },
    {
      key: 'technologies',
      step: 4,
      label: 'Technology scope',
      displayValue: state.technologies.length > 0
        ? state.technologies.map(techLabel).join(', ')
        : 'None selected',
      source: sameTechnologySet(state.technologies, preset.technologies) ? 'wizard-default' : 'user-edited',
      note: sameTechnologySet(state.technologies, preset.technologies) ? presetNote : undefined,
    },
    {
      key: 'carbonPrice',
      step: 5,
      label: 'Carbon price',
      displayValue: `$${state.carbonPrice}/tCO₂`,
      source: Math.abs(state.carbonPrice - preset.carbonPrice) < 1e-9 ? 'wizard-default' : 'user-edited',
      note: Math.abs(state.carbonPrice - preset.carbonPrice) < 1e-9 ? presetNote : undefined,
    },
    {
      key: 'discountRatePct',
      step: 5,
      label: 'Discount rate (WACC)',
      displayValue: `${state.discountRatePct}%`,
      source: Math.abs(state.discountRatePct - preset.discountRatePct) < 1e-9 ? 'wizard-default' : 'user-edited',
      note: Math.abs(state.discountRatePct - preset.discountRatePct) < 1e-9 ? presetNote : undefined,
    },
    {
      key: 'co2Cap',
      step: 5,
      label: 'CO₂ intensity cap',
      displayValue: state.co2CapEnabled ? `≤ ${state.co2CapValue} tCO₂/MWh` : 'Off',
      source: co2CapMatches ? 'wizard-default' : 'user-edited',
      note: co2CapMatches ? presetNote : undefined,
    },
    {
      key: 'renewableFloor',
      step: 5,
      label: 'Renewable share floor',
      displayValue: state.renewableFloorEnabled
        ? `≥ ${state.renewableFloorPct}% (${state.renewableFloorCarrier})`
        : 'Off',
      source: reFloorMatches ? 'wizard-default' : 'user-edited',
      note: reFloorMatches ? presetNote : undefined,
    },
    {
      key: 'loadShedding',
      step: 5,
      label: 'Load-shedding backstop',
      displayValue: state.enableLoadShedding ? `On ($${state.loadSheddingCost}/MWh)` : 'Off',
      source: loadShedMatches ? 'wizard-default' : 'user-edited',
      note: loadShedMatches ? presetNote : undefined,
    },
  ];
}

function buildPathwayConfig(question: WizardQuestionId): PathwayConfig {
  if (question === 'pathway') {
    return {
      planningMode: 'pathway',
      enabled: true,
      snapshotMappingMode: 'repeat_all_snapshots',
      periods: [
        { period: 2025, objectiveWeight: 1, yearsWeight: 5 },
        { period: 2030, objectiveWeight: 1, yearsWeight: 10 },
        { period: 2040, objectiveWeight: 1, yearsWeight: 10 },
      ],
      selectedPeriod: 2025,
    };
  }
  return {
    planningMode: 'single_period',
    enabled: false,
    snapshotMappingMode: 'explicit_period_column',
    periods: [],
    selectedPeriod: null,
  };
}

/**
 * Compile the wizard state into an executable bootstrap plan against existing
 * backend endpoints + a run-controls patch applied immediately after load.
 */
export function buildWizardRunPlan(
  state: WizardState,
  availablePacks: readonly WizardStarterPackSummary[] = [],
): WizardRunPlan {
  const iso3 = normalizeIso3(state.iso3) || DEFAULT_ISO3;
  const matchedPack = findMatchingStarterPack(iso3, state.year, availablePacks);

  const sourceKind = matchedPack ? 'starter-pack' : 'location-model';
  const apiPath = matchedPack
    ? `/api/import/starter-packs/${encodeURIComponent(iso3)}/${encodeURIComponent(String(state.year))}/build`
    : `/api/import/location-model/${encodeURIComponent(iso3)}`;
  const sourceLabel = matchedPack
    ? (matchedPack.label || `${iso3} ${state.year} starter pack`)
    : `${iso3} location model (open data)`;

  const constraints: CustomConstraint[] = [];
  if (state.co2CapEnabled && Number.isFinite(state.co2CapValue) && state.co2CapValue >= 0) {
    constraints.push({
      id: 'wizard-co2-cap',
      enabled: true,
      label: 'Wizard CO₂ intensity cap',
      metric: 'co2_cap',
      carrier: '',
      value: state.co2CapValue,
      unit: 'tCO₂/MWh',
    });
  }
  if (state.renewableFloorEnabled && Number.isFinite(state.renewableFloorPct) && state.renewableFloorPct > 0) {
    constraints.push({
      id: 'wizard-re-floor',
      enabled: true,
      label: `Wizard min ${state.renewableFloorCarrier} share`,
      metric: 'carrier_min_share',
      carrier: state.renewableFloorCarrier,
      value: state.renewableFloorPct,
      unit: '%',
    });
  }

  const preset = QUESTION_PRESETS[state.question];
  const discountRate = Number((Math.max(0, state.discountRatePct) / 100).toFixed(4));
  const snapshotEnd = HORIZON_HOURS[state.horizon];

  const runControlsPatch: WizardRunControlsPatch = {
    snapshotStart: 0,
    snapshotEnd,
    snapshotWeight: state.snapshotWeight,
    carbonPrice: Number.isFinite(state.carbonPrice) ? state.carbonPrice : 0,
    discountRate,
    enableLoadShedding: state.enableLoadShedding,
    loadSheddingCost: Number.isFinite(state.loadSheddingCost) && state.loadSheddingCost > 0
      ? state.loadSheddingCost
      : 1000,
    constraints,
    pathwayConfig: buildPathwayConfig(state.question),
    forceLp: preset.forceLp,
    technologyFocus: [...state.technologies],
    includeTransmission: state.technologies.includes('transmission'),
  };

  const summaryChips: string[] = [
    `${iso3} · ${state.year}`,
    questionLabel(state.question),
    `${snapshotEnd}h · ${state.snapshotWeight}h step`,
    `CO₂ $${runControlsPatch.carbonPrice ?? 0}/t`,
    `WACC ${state.discountRatePct}%`,
  ];
  if (state.co2CapEnabled) {
    summaryChips.push(`Cap ≤ ${state.co2CapValue} tCO₂/MWh`);
  }
  if (state.renewableFloorEnabled) {
    summaryChips.push(`${state.renewableFloorCarrier} ≥ ${state.renewableFloorPct}%`);
  }

  return {
    apiPath,
    payload: { secrets: {} },
    sourceKind,
    sourceLabel,
    runControlsPatch,
    summaryChips,
  };
}

/** Validate the active step before advancing. Returns null when valid. */
export function validateWizardStep(stepIndex: number, state: WizardState): string | null {
  const step = WIZARD_STEPS[stepIndex];
  if (!step) return null;
  if (step.id === 'region') {
    if (!isValidIso3(state.iso3)) {
      return 'Enter a valid 3-letter ISO3 country code (e.g. KOR, DEU, AUS).';
    }
    if (!isValidWizardYear(state.year)) {
      return 'Enter a model year between 2015 and 2050.';
    }
  }
  if (step.id === 'scope') {
    const hasGen = state.technologies.some((t) => t === 'solar' || t === 'wind' || t === 'thermal');
    if (!hasGen) {
      return 'Keep at least one generation technology (Solar PV, Wind, or Gas & thermal) enabled.';
    }
  }
  if (step.id === 'policy') {
    if (!Number.isFinite(state.carbonPrice) || state.carbonPrice < 0) {
      return 'Carbon price must be 0 or greater.';
    }
    if (!Number.isFinite(state.discountRatePct) || state.discountRatePct < 0 || state.discountRatePct > 30) {
      return 'Discount rate (WACC) must be between 0% and 30%.';
    }
    if (state.co2CapEnabled && (!Number.isFinite(state.co2CapValue) || state.co2CapValue < 0)) {
      return 'CO₂ intensity cap must be 0 or greater.';
    }
    if (
      state.renewableFloorEnabled
      && (!Number.isFinite(state.renewableFloorPct) || state.renewableFloorPct <= 0 || state.renewableFloorPct > 100)
    ) {
      return 'Renewable share floor must be between 1% and 100%.';
    }
  }
  return null;
}
