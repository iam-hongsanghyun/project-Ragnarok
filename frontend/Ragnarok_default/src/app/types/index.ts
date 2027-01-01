
// ── Sheet name types ──────────────────────────────────────────────────────────

export type SheetName = string;
export type TsSheetName = string;
export type AnySheetName = SheetName | TsSheetName;

// ── Primitives ────────────────────────────────────────────────────────────────

export type Primitive = string | number | boolean | null;
export type GridRow = Record<string, Primitive>;
export type BrowserFileHandle = any;

// ── UI state ──────────────────────────────────────────────────────────────────

/** Built-in tab names. External tab-modules (Plugins → External modules) mount
 *  under their own manifest id, so any string is a valid workspace tab; the
 *  `KnownWorkspaceTab | (string & {})` shape keeps literal autocompletion for
 *  the built-ins while admitting external ids. */
export type KnownWorkspaceTab = 'Welcome' | 'Build' | 'Data' | 'Forge' | 'Model' | 'Market' | 'PostAnalysis' | 'Settings' | 'Analytics' | 'PhysicalRisk' | 'Siting' | 'Composites' | 'ControlPanel' | 'Chain' | 'MarketSim' | 'Reporting' | 'History' | 'Plugins' | 'Training';
export type WorkspaceTab = KnownWorkspaceTab | (string & {});
export type ModelSubTab = 'Map' | 'Table';
export type AnalyticsSubTab = 'Validation' | 'Result' | 'Analytics' | 'Comparison' | 'Log';
export type ChartMode = 'line' | 'area' | 'bar';
export type ChartSectionType = ChartMode | 'donut';
export type TimeframeOption = 'aggregated' | 'yearly' | 'monthly' | 'weekly' | 'daily' | 'hourly';
export type PlanningMode = 'single_period' | 'pathway';
export type SnapshotMappingMode = 'explicit_period_column' | 'repeat_all_snapshots';

export type ConstraintMetric =
  | 'co2_cap' | 'max_load_shed'
  | 'carrier_max_gen' | 'carrier_min_gen'
  | 'carrier_max_share' | 'carrier_min_share'
  | 'carrier_max_cf' | 'carrier_min_cf'
  | 'carrier_max_cap' | 'carrier_min_cap'
  | 'carrier_max_cap_share' | 'carrier_min_cap_share';

export type ModuleCapability =
  | 'data-importer'
  | 'data-manipulator'
  | 'analytics-pack'
  | 'constraint-pack';

export type ModulePermission =
  | 'filesystem.read'
  | 'filesystem.write'
  | 'network.access'
  | 'workbook.read'
  | 'workbook.write'
  | 'results.read'
  | 'ui.panel'
  | 'ui.action'
  | 'constraints.register'
  | 'analytics.register';

// ── Domain model ──────────────────────────────────────────────────────────────

/**
 * In-memory workbook: a map from sheet name → rows. The set of valid sheet
 * names is driven by the PyPSA schema the backend builds at runtime from the
 * installed PyPSA (`GET /api/config`) — see `SHEETS` and `TS_SHEETS` in `constants/pypsa_schema.ts`. No named
 * fields are baked into the type so the model stays in sync with the schema
 * even when PyPSA adds new components.
 *
 * `createEmptyWorkbook()` in `app/workbook/workbook.ts` pre-populates every
 * documented sheet with `[]`, so `model.generators` etc. are always defined
 * at runtime for any component the schema knows about.
 */
export type WorkbookModel = Record<string, GridRow[]>;

export interface CustomConstraint {
  id: string;
  enabled: boolean;
  label: string;
  metric: ConstraintMetric;
  carrier: string;
  value: number | null;
  unit: string;
}

export interface PathwayPeriodConfig {
  period: number;
  /** Null = emptied: weight 1. */
  objectiveWeight: number | null;
  yearsWeight: number | null;
  /** Period-aware fields from newer backends (assets active in that period
   *  only); absent/null on older runs. */
  installedCapacityMw?: number | null;
  storageCapacityMw?: number | null;
  /** Annuity of the extendable assets active in the period, before the
   *  investment-period weighting. */
  capexAnnual?: number | null;
}

export interface PathwayConfig {
  planningMode: PlanningMode;
  enabled: boolean;
  snapshotMappingMode: SnapshotMappingMode;
  periods: PathwayPeriodConfig[];
  selectedPeriod: number | null;
  /** Rate per year (0.03 = 3 %) that sets the objective weight of every period. Absent = the typed weights. */
  socialDiscountRate?: number;
}

export interface RollingWindowSummary {
  index: number;
  solvedStart: string;
  solvedEnd: string;
  acceptedStart: string;
  acceptedEnd: string;
  solvedCount: number;
  acceptedCount: number;
  periods: number[];
}

export interface RollingHorizonConfig {
  enabled: boolean;
  /** `null` = not stated yet; a run that rolls by fixed hours is then refused. */
  horizonSnapshots: number | null;
  overlapSnapshots: number | null;
  /** Window / overlap in HOURS (the unit the UI and MCP use). The backend converts them to PyPSA's snapshot counts with the
   *  weights the run uses (ceil(hours / step)); when set they win over the snapshot counts. */
  horizonHours?: number;
  overlapHours?: number;
  /** Soft terminal SOC target on the last window. An explicit rolling option, default OFF. */
  terminalSoc?: boolean;
  /** Price of one MWh of terminal-SOC shortfall (currency/MWh). Absent = automatic: 2 x the highest generator marginal
   *  cost, floor 1.0 (backend `auto_terminal_penalty`). Only read when `terminalSoc` is on. */
  terminalSocPenalty?: number;
  /** Derived (horizon - overlap); echoed for display, the backend recomputes it. */
  stepSnapshots: number | null;
  /** 'hours' (fixed length, horizon / overlap) or 'month' (one window per calendar month, starting on the 1st; each also
   *  solves `lookaheadDays` of the next month and commits its own month only). Absent = 'hours'. */
  window?: 'hours' | 'month';
  /** Calendar-month windows: days of the next month each window also solves (re-solved by the next window). */
  lookaheadDays?: number;
  /** Calendar-month windows: day of the month a window starts on (1-28). Absent = 1. */
  monthStartDay?: number;
  /** Fixed-length windows: a date at which a window starts; the others are whole steps away. Absent = the first snapshot. */
  windowAnchor?: string;
}

/** Sampled snapshot blocks ("test run"): solve a reduced snapshot set,
 *  weighted so totals represent the full window. mode 'count' = N equally
 *  spaced blocks; 'gap' = block + gap repeating; 'average' = ONE synthetic
 *  block holding the positional mean of every period (an "average week" —
 *  exact energy totals, smoothed peaks). */
export interface SamplingConfig {
  enabled: boolean;
  /** `null`, here and below = not stated yet; a run that samples is refused while its mode needs it. */
  mode: 'count' | 'gap' | 'average' | null;
  blockSize: number | null;
  blockCount: number | null;
  gapSnapshots: number | null;
  /** Multiply start_up_cost / shut_down_cost of committable units by the representation factor (PyPSA charges them per
   *  event, unweighted). Backend default true; a preset carries the key only when it is turned OFF (`false`). */
  scaleStartUpCosts?: boolean;
}

export interface StochasticScenarioOverride {
  id: string;
  sheet: string;
  attribute: string;
  scopeType: 'all' | 'name' | 'carrier';
  scopeValue: string;
  operation: 'multiply' | 'set';
  value: number | null;
}

export interface StochasticScenarioConfig {
  id: string;
  name: string;
  weight: number | null;
  overrides: StochasticScenarioOverride[];
}

export interface StochasticConfig {
  enabled: boolean;
  scenarios: StochasticScenarioConfig[];
}

export interface CarbonPriceScheduleEntry {
  year: number;
  /** Month the price starts in (1-12); absent = January. */
  month?: number;
  price: number;
}

/** A named, reusable carbon-price schedule in the project's carbon library. */
export interface CarbonScheduleProfile {
  id: string;
  name: string;
  schedule: CarbonPriceScheduleEntry[];
}

export interface SecurityConstrainedConfig {
  enabled: boolean;
  /** Secure only these passive branches: a line name, or `Transformer:<name>`. Absent or empty = every line and transformer. */
  branchOutages?: string[];
}

/** Economic retirement: which units may lose capacity that no longer pays its yearly fixed cost (backend/app/retirement). */
export interface RetirementRule {
  component: 'generators' | 'storage_units' | 'links' | 'processes';
  /** A row whose `column` holds one of `values` may retire. */
  column: string;
  values: string[];
}

export interface RetirementConfig {
  enabled: boolean;
  /** `all`: every unit of the electric system with a stated fixed cost. `selected`: those of a rule or with can_retire = true. */
  units: 'selected' | 'all';
  rules: RetirementRule[];
  wholeUnits: boolean;
  /** What one part of the system has of its own; a value it does not state is the common one above. */
  parts?: Partial<Record<RetirementPartId, RetirementPartConfig>>;
}

/** The parts that register with the retirement calculation (backend/app/retirement/parts.py). */
export type RetirementPartId = 'generation' | 'renewables' | 'storage';
export type RetirementPartConfig = Partial<Omit<RetirementConfig, 'parts'>>;

/** Procurement (backend/market/procurement): a run solves the site of the buyer instead of the whole model. */
export interface ProcurementConfig { enabled: boolean }

/** Capacity market: a requirement with its price, or a stated payment (backend/market/market/capacity). A blank number is null. */
export interface CapacityMarketConfig {
  enabled: boolean;
  mode: 'clearing' | 'fixed';
  requirement: 'peak' | 'mw' | 'target';
  /** Over the highest load, %. */
  marginPct: number | null;
  /** MW of credited capacity. */
  requirementMw: number | null;
  /** Currency per MW and year; null = none may be missing. */
  shortfallPrice: number | null;
  /** Currency per credited MW and year. */
  payment: number | null;
  /** Capacity credit by carrier, 0 to 1; the column capacity_credit of a unit goes before it. */
  credits: { carrier: string; credit: number | null }[];
}

/** Operating-reserve co-optimization — units keep headroom so the system can
 *  cover a contingency; surfaces a reserve price alongside the energy price. */
/** Day-ahead and real-time run: each rolling window is planned on a forecast, then operated with the actual values. */
export interface DayAheadConfig {
  enabled: boolean;
  /** Length of one real-time interval (h); null = one snapshot. */
  intervalHours: number | null;
  /** How far real time looks past its interval (h); null = to the end of the day-ahead window. */
  lookaheadHours: number | null;
  /** Hours after the interval whose actual values real time knows. */
  knownHours: number;
  /** Standard deviation of the forecast error, % of the actual value. */
  loadErrorPct: number;
  windErrorPct: number;
  solarErrorPct: number;
  /** Correlation of an error with that of the hour before, 0 to 1; null = not stated, needed with an error above. */
  errorPersistence: number | null;
  /** Correlation between assets of one kind, 0 to 1; null = not stated, needed with an error above. */
  errorCorrelation: number | null;
  seed: number;
  /** A committable unit with at least this minimum up time (h) keeps its day-ahead state. */
  slowMinUpHours: number;
  /** Share of the reserve requirement still held in the interval that is settled, %. */
  reserveHeldPct: number;
  /** Price band of the storage level a shorter look-ahead follows, %. */
  storageBandPct: number;
  outages: 'known' | 'surprise';
  pricing: boolean;
}

export interface ReserveConfig {
  enabled: boolean;
  /** 'both' = fraction + largest unit; 'fixed' = requirementMw alone. */
  requirementType: 'fraction' | 'largestUnit' | 'both' | 'fixed';
  /** Share of demand held as spinning reserve (0.1 = 10%). */
  fraction: number | null;
  /** MW added to the requirement at every snapshot (a grid code's reserve); the whole requirement when 'fixed'. */
  requirementMw?: number | null;
  /** 'thermal' excludes variable renewables from eligible reserve providers. */
  providers: 'all' | 'thermal';
  /** Only generators this selector names hold reserve: column=value|value&column2=value (e.g. fuel=coal|lng). */
  providerSelector?: string;
  /** Only a generating unit holds reserve: r <= (1 - m) / m x p (committable units: their status). */
  spinning?: boolean;
  /** Minimum stable load m in (0, 1) for the spinning rule; column reserve_min_load_pu overrides it per generator. */
  minStableLoad?: number | null;
  /** Storage units hold reserve from standstill, within their headroom and stored energy. */
  includeStorageUnits?: boolean;
  /** Flexible demand holds reserve too: what it can draw less and still make up. */
  includeFlexDemand?: boolean;
  /** Only these shift, reduce or serve resources, separated by commas; blank: all. */
  flexDemandNames?: string;
  /** Hours storage and flexible demand must be able to sustain their reserve; needed when they hold it. */
  reserveDurationHours?: number | null;
  /** Currency per MW and hour of reserve held, added to the objective (usually 0). */
  reserveCost: number | null;
  /** Penalty for missing reserve, currency per MW and hour. Absent or null: the requirement must hold. */
  shortfallPrice?: number | null;
  /** Name of this product in the results (default Reserve). */
  name?: string;
  /** Shares of the available wind and solar output added to the requirement, for their forecast error. */
  windError?: number | null;
  solarError?: number | null;
  /** Minutes: a generator holds at most what it ramps in this time. Absent or null: no such limit. */
  responseMinutes?: number | null;
  /** Column of the buses sheet whose values are the regions: one requirement and price for each. Absent: the whole system. */
  regionColumn?: string;
  /** What differs in a region; a region without a row has the values of the product. */
  regions?: ReserveRegion[];
  /** Reserve that may be held in other regions. */
  regionSharing?: ReserveSharing[];
  /** Further products, up or down, held at the same time. */
  products?: ReserveProduct[];
}

/** The requirement of one region; an absent or null field has the value of the product. */
export interface ReserveRegion {
  region: string;
  /** none: this region has no requirement, but may hold reserve for others. */
  requirementType?: ReserveConfig['requirementType'] | 'none';
  fraction?: number | null;
  requirementMw?: number | null;
  windError?: number | null;
  solarError?: number | null;
  shortfallPrice?: number | null;
}

export interface ReserveSharing {
  to: string;
  /** Absent or null: all other regions together. */
  from?: string | null;
  /** Absent, null or 0: none. */
  mostMw?: number | null;
}

/** One more reserve product; its fields mean what they mean in ReserveConfig. */
export interface ReserveProduct {
  name: string;
  direction: 'up' | 'down';
  /** fixed when absent; a downward product takes fraction or fixed. */
  requirementType?: ReserveConfig['requirementType'];
  fraction?: number | null;
  requirementMw?: number | null;
  windError?: number | null;
  solarError?: number | null;
  responseMinutes?: number | null;
  reserveDurationHours?: number | null;
  providers?: ReserveConfig['providers'];
  providerSelector?: string;
  spinning?: boolean;
  includeStorageUnits?: boolean;
  includeFlexDemand?: boolean;
  flexDemandNames?: string;
  reserveCost?: number | null;
  shortfallPrice?: number | null;
  /** As in ReserveConfig. */
  regionColumn?: string;
  regions?: ReserveRegion[];
  regionSharing?: ReserveSharing[];
}

/** Thermal forced-outage Monte-Carlo reliability run — samples random generator
 *  up/down states (EFOR + repair time) across many synthetic years and reports
 *  the DISTRIBUTION of loss-of-load (LOLE) and expected unserved energy (EUE). */
export interface OutageMcConfig {
  enabled: boolean;
  /** Monte-Carlo samples (synthetic years). */
  nMembers: number | null;
  seed: number | null;
  /** EFOR fallback used when a generator has no explicit forced-outage rate. */
  forcedOutageRate: number | null;
  /** Mean time to repair, hours. */
  mttrHours: number | null;
  includeRenewableEnsemble: boolean;
  /** Opt-in: raise each generator's FOR by its Physical Risk portfolio damage
   *  ratio (expected annual impact / asset value, capped) before sampling.
   *  Backend-computed from `physicalRiskSessionId`'s latest completed run. */
  physicalRiskUplift: boolean;
  /** Physical Risk tab session id to source the damage ratios from. */
  physicalRiskSessionId: string;
  /** Highest damage-ratio uplift of one unit; absent = no limit. */
  upliftCap?: number | null;
  /** Highest own rate plus uplift; absent = no limit. */
  maxTotalOutageRate?: number | null;
  /** For every reliability study: demand and units of the electricity buses only. */
  electricityOnly?: boolean;
  /** For every reliability study: hours a window is scaled to; absent = 8760. */
  hoursPerYear?: number | null;
  /** Adequacy readout: members (absent = 200), spread of the profiles (absent = none), seed (absent = 11). */
  readoutMembers?: number | null;
  readoutVariability?: number | null;
  readoutSeed?: number | null;
  /** Hour-to-hour correlation of those profiles (0-1); absent = 0. */
  readoutAutocorrelation?: number | null;
  /** Bars of the histogram of unserved energy; absent = 12. */
  histogramBins?: number | null;
}

/** Correlated multi-driver Monte-Carlo reliability run — a common weather-driven
 *  stress factor pushes demand UP while renewable output and hydro inflow drop
 *  together (a cold-calm event), so the reliability distribution captures the
 *  co-movement that independent draws miss. */
export interface CorrelatedSamplingConfig {
  enabled: boolean;
  /** Monte-Carlo samples (synthetic years). */
  nMembers: number | null;
  seed: number | null;
  /** Sensitivity of demand to the common stress factor. */
  loadSensitivity: number | null;
  /** Sensitivity of renewable output to the common stress factor. */
  renewableSensitivity: number | null;
  /** Sensitivity of hydro inflow to the common stress factor. */
  inflowSensitivity: number | null;
  /** Idiosyncratic (independent) demand noise, std dev. */
  loadStd: number | null;
  /** Idiosyncratic (independent) renewable noise, std dev. */
  renewableStd: number | null;
  /** Idiosyncratic (independent) hydro inflow noise, std dev. */
  inflowStd: number | null;
  /** Generator carriers whose output follows the inflow. */
  inflowCarriers?: string[];
}

/** Effective Load-Carrying Capability (ELCC / capacity credit) — the perfectly-
 *  firm MW each resource (wind/solar/storage) can replace at equal reliability
 *  (LOLE). Computed by binary-searching firm capacity against the outage-
 *  inclusive LOLE; reuses the outage-Monte-Carlo backdrop (EFOR + MTTR). */
export interface ElccConfig {
  enabled: boolean;
  /** Monte-Carlo samples (synthetic years) for the outage-inclusive LOLE. */
  nMembers: number | null;
  seed: number | null;
  /** EFOR fallback used when a generator has no explicit forced-outage rate. */
  forcedOutageRate: number | null;
  /** Mean time to repair, hours. */
  mttrHours: number | null;
  /** Loss of load above the baseline that counts as equal, h/year; absent = 0.05. */
  toleranceHours?: number | null;
  /** Steps of the search for the firm MW; absent = 20. */
  maxIterations?: number | null;
  /** Carriers to evaluate; empty = auto (variable renewables + storage). */
  carriers: string[];
}

/** Convergence-controlled sampling — draws the forced-outage Monte Carlo in
 *  batches until the target reliability metric's standard error falls below
 *  a tolerance, so the ensemble size is defensible rather than a fixed guess.
 *  Optional maintenance placement schedules planned outages into low-load
 *  windows and folds them into the risk. */
export interface ConvergenceConfig {
  enabled: boolean;
  targetMetric: 'eue' | 'lole';
  /** Relative standard error at which sampling stops. */
  tolerance: number | null;
  /** Samples drawn per batch. */
  batchSize: number | null;
  /** No stop before this many samples; absent = 100. */
  minMembers?: number | null;
  /** Metric below which the estimate counts as zero; absent = 0.000001. */
  zeroEstimate?: number | null;
  /** Level of the confidence interval (0-1); absent = 0.95. */
  confidenceLevel?: number | null;
  /** Hard cap on total samples even if not converged. */
  maxMembers: number | null;
  seed: number | null;
  /** EFOR fallback used when a generator has no explicit forced-outage rate. */
  forcedOutageRate: number | null;
  /** Mean time to repair, hours. */
  mttrHours: number | null;
  maintenanceEnabled: boolean;
  /** Length of each planned maintenance outage, weeks. */
  maintenanceWeeks: number | null;
  /** Carriers to schedule maintenance for; empty = auto. */
  maintenanceCarriers: string[];
}

/** LMP decomposition — splits each bus's locational marginal price into an
 *  energy component (uniform system/reference price) and a congestion
 *  premium, and reports congestion rent per line/link. Post-process only;
 *  does not change the solve. */
export interface LmpDecompositionConfig {
  enabled: boolean;
  referenceMode: 'load-weighted' | 'min' | 'bus';
  /** Bus name used as the energy-price reference; only meaningful when
   *  `referenceMode === 'bus'`. */
  referenceBus: string;
  /** Share of the capacity from which a branch counts as congested; absent = 0.99. */
  congestedAt?: number | null;
  /** Price difference between buses that counts as none (currency/MWh); absent = 0.000001. */
  priceTolerance?: number | null;
  /** Output below which a unit counts as off in the price setting (MW). */
  offBelowMw?: number | null;
}

/** Default ramp rate (fraction of p_nom per HOUR) for units without their own. The time-units module writes PyPSA's
 *  per-snapshot ramp_limit_up/down as min(1, rate × hours per snapshot) at the run's weights; PyPSA's constraint enforces it. */
export interface RampConfig {
  enabled: boolean;
  /** Max upward ramp, fraction of p_nom per hour (0.5 = 50%/h). */
  rampLimitUp: number | null;
  /** Max downward ramp, fraction of p_nom per hour. */
  rampLimitDown: number | null;
  /** 'thermal' excludes variable renewables from the ramp limit. */
  appliesTo: 'all' | 'thermal';
  /** Generator carriers the limit applies to, in the place of `appliesTo`. Absent or empty = `appliesTo` decides. */
  carriers?: string[];
}

/** Power-flow study mode — solve network physics (pf/lpf) instead of an LP. */
export interface PowerFlowConfig {
  enabled: boolean;
  /** true → linear (DC) lpf(); false → AC Newton-Raphson pf(). */
  linear: boolean;
}

/** Strategic price-maker analysis (B4) riding the market simulation: sweep the
 *  owner's strategy against the clearing engine, take the best response. */
export interface StrategicBiddingConfig {
  enabled: boolean;
  owner: string;
  strategy: 'markup' | 'withhold';
  /** Grid top for the bid adder (currency/MWh) when strategy = markup. */
  maxAdder: number | null;
  /** Grid top for the withheld capacity fraction (0–1) when strategy = withhold. */
  maxWithholdPct: number | null;
  steps: number | null;
  /** Optional second strategic owner — alternating best responses (≈ Nash). */
  rivalOwner: string;
  rounds: number | null;
}

/** Market-simulation study mode (B2) — rule-based merit-order clearing on a
 *  single zone, not an optimisation. */
export interface MarketSimConfig {
  enabled: boolean;
  /** Settlement: every dispatched unit paid the clearing price, or its own bid. */
  pricing: 'uniform' | 'payAsBid';
  /** Price applied to unserved energy (currency/MWh). */
  voll: number | null;
  /** Storage price-threshold rule: charge at/below this price quantile… */
  chargeQuantile: number | null;
  /** …and discharge at/above this one. */
  dischargeQuantile: number | null;
  /** Clearing model: single-sided merit order (fixed demand) or a two-sided
   *  auction where a share of demand bids a willingness-to-pay. */
  clearingModel: 'singleSided' | 'twoSided';
  /** Share of demand that is price-elastic (0–1), two-sided only. */
  demandElasticFraction: number | null;
  /** Elastic demand's willingness to pay (currency/MWh), two-sided only. */
  demandWtp: number | null;
  /** Extra elastic demand steps (a stepped demand curve), two-sided only.
   *  Each step is a share of load willing to pay up to its own WTP. */
  demandBids?: { fraction: number | null; wtp: number | null }[];
  /** Offers by generator name: a fixed bid, an adder on its cost (both currency/MWh), MW kept out of the market. */
  bids?: Record<string, number>;
  markups?: Record<string, number>;
  withheldMw?: Record<string, number>;
  /** Strategic price-maker analysis (B4) — optional. */
  strategic?: StrategicBiddingConfig;
  /** How an hour is cleared: from the cheapest offer up on one zone, or as an auction with blocks, zones and unit limits. */
  engine?: 'stack' | 'auction';
  auction?: AuctionConfig;
}

/** Settings of the auction (backend/market/market/rules/auction.py). */
export interface AuctionConfig {
  network: 'single' | 'zones' | 'nodes';
  /** Column of the buses sheet with the zone. */
  zoneColumn: string;
  zoneLimits: 'lines' | 'sheet';
  /** Hours cleared together; 0 = the whole run. */
  hours: number | null;
  unitCommitment: boolean;
  ramps: boolean;
  storage: 'rule' | 'cleared';
  blockLoss: 'mark' | 'drop' | 'exact';
  makeWhole: boolean;
  mipGap: number | null;
}

export type AuctionBlockStatus = 'accepted' | 'part' | 'loss' | 'rejected' | 'rejectedInTheMoney' | 'dropped' | 'notPossible';

export interface AuctionResult {
  settings: Pick<AuctionConfig, 'network' | 'hours' | 'unitCommitment' | 'ramps' | 'storage' | 'makeWhole' | 'blockLoss'>;
  auctions: number;
  solves: number;
  gap: number;
  welfare: number;
  zones: { zone: string; avgPrice: number; minPrice: number; maxPrice: number; loadMWh: number; generationMWh: number; unservedMWh: number; loadPayment: number | null }[];
  zonePrices: { label: string; timestamp: string; period: number | null; values: Record<string, number> }[];
  connections: { name: string; from: string; to: string; forwardMWh: number; backMWh: number; fullHours: number; rent: number | null }[];
  blocks: {
    name: string; generator: string; zone: string; from: string; to: string; offerPrice: number; quantityMW: number; accepted: number; energyMWh: number;
    averagePrice: number | null; surplus: number; reserveSurplus?: number; status: AuctionBlockStatus; parent: string | null; group: string | null;
  }[];
  settlement: { loadPayment: number; unitRevenue: number; storageRevenue: number; congestionRent: number; makeWhole: number; makeWholePerMWh: number; reservePayment?: number };
  /** One entry per reserve product of the run; MWh = MW held times hours. */
  reserves?: {
    name: string; direction: 'up' | 'down'; avgPrice: number; maxPrice: number; requiredMWh: number; heldMWh: number; missingMWh: number; payment: number;
    units: { name: string; heldMWh: number; revenue: number }[];
  }[];
}

export interface MarketSimUnit {
  name: string;
  carrier: string;
  bid: number;
  marginalCost: number;
  energyMWh: number;
  revenue: number;
  cost: number;
  profit: number;
  capacityFactor: number;
  priceSettingHours: number;
  /** Auction only. */
  makeWhole?: number;
  starts?: number;
  startCost?: number;
  reserveMWh?: number;
  reserveRevenue?: number;
}

/** Per-participant (owner) profit from the auction clearing. */
export interface MarketParticipant {
  participant: string;
  energyMWh: number;
  revenue: number;
  cost: number;
  profit: number;
  capacityMW: number;
  priceSettingHours: number;
  unitCount: number;
}

/** One supply offer in the auction book (sorted bid stack). */
export interface AuctionOffer {
  name: string;
  carrier: string;
  bid: number;
  capacityMW: number;
  cumulativeMW: number;
  dispatchedMW: number;
  marginal: boolean;
}

/** The bid stack at the representative (highest-price) hour. */
export interface AuctionBook {
  hourLabel: string;
  timestamp: string;
  clearingPrice: number;
  clearedMW: number;
  firmDemandMW: number;
  elasticDemandMW: number;
  wtp: number | null;
  unservedMW: number;
  curtailedMW: number;
  offers: AuctionOffer[];
  /** The zone of these offers; null with one zone. */
  zone?: string | null;
}

export interface MarketSimulationResult {
  pricing: string;
  voll: number;
  clearingModel: 'singleSided' | 'twoSided';
  demandWtp: number | null;
  elasticFraction: number;
  currency: string;
  summary: {
    avgPrice: number;
    peakPrice: number;
    totalLoadMWh: number;
    totalCost: number;
    unservedMWh: number;
    unservedHours: number;
    curtailedMWh?: number;
  };
  units: MarketSimUnit[];
  participants: MarketParticipant[];
  auctionBook: AuctionBook;
  /** Null when the merit-order stack cleared the market. */
  auction?: AuctionResult | null;
  storage: {
    name: string;
    energyChargedMWh: number;
    energyDischargedMWh: number;
    arbitrageRevenue: number;
  }[];
}

export interface StrategyCurvePoint {
  level: number;
  ownerProfit: number;
  avgPrice: number;
  consumerCost: number;
  unservedMWh: number;
}

export interface StrategicBiddingResult {
  owner: string;
  strategy: 'markup' | 'withhold';
  currency: string;
  ownerUnits: string[];
  baseline: { profit: number; avgPrice: number; consumerCost: number };
  curve: StrategyCurvePoint[];
  best: StrategyCurvePoint & {
    profitUplift: number;
    priceUplift: number;
    consumerCostDelta: number;
  };
  equilibrium: {
    rivalOwner: string;
    rounds: { round: number; ownerLevel: number; rivalLevel: number }[];
    converged: boolean;
    ownerLevel: number;
    rivalLevel: number;
  } | null;
  notes: string[];
}

/** Per-bus voltage magnitude (pu) across the modelled snapshots. */
export interface VoltageProfileEntry {
  bus: string;
  min: number;
  mean: number;
  max: number;
}

/** Backend power-flow result block (present only on a pf/lpf run). */
export interface PowerFlowResult {
  linear: boolean;
  method: string;
  converged: boolean;
  iterations: number;
  maxError: number;
  /** Non-null when the flow failed to run (e.g. missing reactance / slack). */
  error: string | null;
  voltageProfile: VoltageProfileEntry[];
  lossesMwh: number;
  peakLossMw: number;
  currency: string;
}

/** One row of PyPSA's statistics() table — a component/carrier slice. */
export interface StatisticsRow {
  component: string;
  carrier: string;
  /** Pathway runs: one row per (component, carrier, period). */
  period?: number | null;
  values: Record<string, number | null>;
}

/** PyPSA statistics() passthrough: the metric columns + per-carrier rows. */
export interface StatisticsResult {
  columns: string[];
  rows: StatisticsRow[];
  /** Pathway runs: the investment periods present in `rows`; [] otherwise. */
  periods?: number[];
}

/** One snapshot of the price-formation view (Tier 0). */
export interface PriceFormationRow {
  snapshot: string;
  price: number;
  demand: number;
  residualDemand: number;
  renewableShare: number;
  /** Carrier of the price-setting (most expensive dispatched) generator. */
  marginalCarrier: string;
  /** Carrier of the unit inside its limits that the price follows ('' = none); absent in older runs. */
  setterCarrier?: string;
  setterComponent?: string;
}

/** How often / at what price each carrier set the price. */
export interface PriceFormationMarginalCarrier {
  carrier: string;
  hours: number;
  shareOfHours: number;
  avgPrice: number;
}

/** Price-formation view (Tier 0) — price vs residual demand & marginal carrier. */
export interface PriceFormationResult {
  currency: string;
  series: PriceFormationRow[];
  marginalSummary: PriceFormationMarginalCarrier[];
  setterSummary?: PriceFormationMarginalCarrier[];
  hoursWithoutSetter?: number;
}

/** Run-length on/off segment of a committable unit's status. */
export interface CommitmentSegment {
  on: boolean;
  length: number;
}

/** One committable generator's commitment summary (Tier 1). */
export interface CommitmentGenerator {
  name: string;
  carrier: string;
  starts: number;
  startUpCost: number;
  startUpCostTotal: number;
  onlineHours: number;
  onlineFraction: number;
  minUpTime: number;
  minDownTime: number;
  segments: CommitmentSegment[];
}

export interface CommitmentCarrier {
  carrier: string;
  starts: number;
  startUpCostTotal: number;
  units: number;
}

/** One piecewise-linear curve (PyPSA >= 1.3) and its solved `*_piecewise_opt` (P30). */
export interface PiecewiseCurveResult {
  component: string;
  list: string;
  name: string;
  attribute: string;
  xAttribute: string;
  shape: 'convex' | 'linear' | 'nonconvex';
  breakpoints: Array<{ x: number; y: number }>;
  solved?:
    | { averagePerMWh: number; minPerMWh: number; maxPerMWh: number; energyMWh: number; operatingCost: number }
    | { averagePerUnit: number; capacityOpt: number; annualCost: number };
}

export interface PiecewiseResult {
  curves: PiecewiseCurveResult[];
  /** Operating cost carried by marginal_cost curves (adds into the LP objective). */
  totalOperatingCost: number;
  /** Annual capital cost carried by capital_cost curves. */
  totalCapitalCost: number;
}

/** One maintainable unit's solved schedule (P11). `segments` are run-length; `on` = in maintenance. */
export interface MaintenanceUnit {
  name: string;
  component: string;
  events: number;
  hoursInMaintenance: number;
  maintenancePu: number;
  segments: CommitmentSegment[];
}

/** Scheduled-maintenance view (PyPSA >= 1.4 `maintenance` / `maintenance_start`). */
export interface MaintenanceResult {
  units: MaintenanceUnit[];
  totals: { unitCount: number; events: number };
}

/** One phase-shifting transformer's optimised angle (P12). Angles in degrees. */
export interface PhaseShifterRow {
  name: string;
  phaseShiftMinDeg: number;
  phaseShiftMaxDeg: number;
  meanDeg: number;
  minDeg: number;
  maxDeg: number;
  /** Fraction of snapshots (0..1) at either bound. */
  shareAtBound: number;
  series: Array<{ snapshot: string; phaseShiftDeg: number }>;
}

export interface PhaseShiftersResult {
  unit: 'degrees';
  transformers: PhaseShifterRow[];
}

/** Response of POST /api/statistics/query (P31). */
export interface StatisticsQueryResponse {
  metric: string;
  groupby: string[] | null;
  busCarrier: string[] | null;
  aggregateTime: string | boolean;
  atPort: boolean;
  /** Parameters the metric does not accept (dropped by the backend). */
  ignoredParameters: string[];
  levels: string[];
  columns: string[];
  rows: Array<{ key: Record<string, string>; values: Record<string, number | null> }>;
  /** What a user's limit shortened. */
  notes?: string[];
}

/** Unit-commitment view (Tier 1) — starts, start-up costs, on/off patterns. */
export interface CommitmentResult {
  currency: string;
  snapshotCount: number;
  generators: CommitmentGenerator[];
  byCarrier: CommitmentCarrier[];
  totals: { committableCount: number; starts: number; startUpCostTotal: number };
}

/** N-1 contingency study mode — branch loading under each single outage. */
export interface ContingencyConfig {
  enabled: boolean;
  /** Rating after an outage as a share of `s_nom`; absent = 1. */
  ratingFactor?: number;
}

/** MGA (modelling-to-generate-alternatives) — map the near-optimal capacity
 *  space. Layered on top of a normal optimise run. `carriers` empty = explore
 *  every extendable-generator carrier (backend-capped). */
export interface MgaConfig {
  enabled: boolean;
  /** Cost slack: alternatives stay within `1 + slack` of the optimal cost. `null` = not set; a run then asks for it. */
  slack: number | null;
  carriers: string[];
}

/** PPA contract modeler (PP1) — value a fixed-price PPA against the run LMP. */
export interface PpaConfig {
  enabled: boolean;
  /** Owner whose generation backs the PPA (for volumeType 'generation'). */
  owner: string;
  /** 'generation' = the owner's hourly output; 'flat' = a constant MW block. */
  volumeType: 'generation' | 'flat';
  flatMW: number | null;
  strikePrice: number | null;
  /** What the seller is paid; absent = cfd (strike less price). */
  structure?: 'cfd' | 'floor' | 'cap' | 'collar';
  capPrice?: number | null;
  /** Price the contract settles at; absent = own bus of a unit, mean of all buses for a block. */
  settlement?: 'default' | 'bus' | 'system';
  settlementBus?: string;
  includeStorage?: boolean;
  /** 24 factors on the block by hour of the day; absent = the same all day. */
  shape?: number[];
  shapeWeekdaysOnly?: boolean;
  /** Share of the hours in the peak block of the comparison; absent = no peak block. */
  peakShare?: number | null;
}

/** PPA valuation result (PP1) — settlement vs spot, both sides. */
export interface PpaResult {
  owner: string;
  volumeType: 'generation' | 'flat';
  currency: string;
  strikePrice: number;
  energyMWh: number;
  avgSpotPrice: number;
  spotValue: number;
  contractValue: number;
  /** CfD settlement to the seller (= contract − spot); buyer is its negative. */
  sellerNet: number;
  buyerNet: number;
  structure?: PpaConfig['structure'];
  capPrice?: number;
  notes?: string[];
}

/** PPA opportunity explorer (DW4) — candidate contract shapes ranked by capture. */
export interface PpaExplorerShape {
  shape: string;
  energyMWh: number;
  avgSpotPrice: number;
  sellerNet: number;
  buyerNet: number;
}

export interface PpaExplorerResult {
  currency: string;
  strikePrice: number;
  shapes: PpaExplorerShape[];
}

/** Demand response (M2) — shiftable load: consumption moves in time (energy
 *  conserved), unlike load shedding which drops it. */
export interface DemandResponseConfig {
  enabled: boolean;
  /** Loads to make shiftable; empty = all loads. */
  loads: string[];
  /** Buffer power as a fraction of each load's peak (0–1). */
  shiftFraction: number | null;
  /** Buffer duration (hours); shiftable energy = power × hours. */
  maxShiftHours: number | null;
  /** Price-elastic demand (a stepped willingness-to-pay curve). */
  elasticEnabled: boolean;
  /** Fraction of each load that is price-responsive (0–1). */
  elasticFraction: number | null;
  /** Highest willingness-to-pay tier (/MWh); the curve ramps down to ~0. */
  wtpMax: number | null;
  /** Equal steps the demand curve is cut into. */
  elasticTiers?: number | null;
}

export interface DemandResponseLoad {
  name: string;
  shiftedMWh: number;
  peakBeforeMW: number;
  peakAfterMW: number;
  peakReductionPct: number;
}

export interface DemandResponseResult {
  loads: DemandResponseLoad[];
  totalShiftedMWh: number;
}

/** One EV fleet of the EV fleets module (`ui:ev-fleet:config`); blank optional fields take the server's defaults. */
export interface EvFleetSpec {
  name: string;
  bus: string;
  vehicles?: number;
  batteryKWh?: number;
  chargerKW?: number;
  dailyKWh?: number;
  chargeEfficiency?: number;
  dischargeEfficiency?: number;
  v2gShare?: number;
  initialSoc?: number;
  degradationCost?: number;
  cyclic?: boolean;
  availability?: number[];
  driving?: number[];
}

export interface EvFleetConfig {
  fleets: EvFleetSpec[];
}

/** One fleet's outcome in a run (energies in MWh at the grid bus, driving at the battery; money in the model's currency). */
export interface EvFleetOutcome {
  name: string;
  bus: string;
  batteryMWh: number;
  chargedMWh: number;
  v2gMWh: number;
  drivingMWh: number;
  peakChargeMW: number;
  peakV2gMW: number;
  chargingCost: number;
  v2gRevenue: number;
  degradationCost: number;
  v2gCycles: number;
  avgChargePrice: number | null;
  avgV2gPrice: number | null;
}

export interface EvFleetsResult {
  fleets: EvFleetOutcome[];
  totalChargedMWh: number;
  totalV2gMWh: number;
  totalDrivingMWh: number;
}

/** Price-elastic demand outcome (M2) — demand reduced where price beat its WTP. */
/** Outcome of the flexible demand resources (sheet RAGNAROK_FlexDemand), one row each. */
export interface FlexDemandResult {
  resources: {
    name: string;
    kind: 'shift' | 'reduce' | 'serve' | 'site';
    /** The load (shift, reduce) or bus (serve, site). */
    place: string;
    energyMWh: number;
    peakMW: number;
    /** Only for `serve`. */
    unservedMWh: number | null;
    cost: number | null;
    /** Only for a site: the load or `serve` resource it draws for, and the energy that arrives there after the loss. */
    serves?: string;
    servedMWh?: number;
    /** Period of the energy, and what was done in each one, by its first snapshot. Only when the resource states one. */
    per?: string;
    periods?: { from: string; energyMWh: number; calls?: number }[];
    /** Only for a reduction with limits on its calls. Relaxed (chain LT and MT, Force LP): there are no calls to count. */
    callsRelaxed?: boolean;
    calls?: number;
    longestCallH?: number;
  }[];
}

export interface PriceElasticLoad {
  name: string;
  reducedMWh: number;
  avgWtp: number;
}

export interface PriceElasticResult {
  loads: PriceElasticLoad[];
  totalReducedMWh: number;
}

/** ESS business-case builder (DW3) — battery size sweep vs arbitrage. */
export interface EssConfig {
  enabled: boolean;
  /** Bus to site the battery; '' = auto (most price-volatile bus). */
  bus: string;
  /** Storage duration (hours at rated power). */
  maxHours: number | null;
  capitalCostPerMW: number | null;
  minSizeMW: number | null;
  maxSizeMW: number | null;
  steps: number | null;
  /** Round-trip efficiency (0–1). */
  roundTripEfficiency: number | null;
  /** Annualised capital cost of energy capacity (currency per MWh per year). Optional, like the rest below. */
  capitalCostPerMWh?: number | null;
  /** Fixed O&M (currency per MW per year). */
  fixedOmPerMWYear?: number | null;
  /** Cost per MWh discharged. */
  variableCostPerMWh?: number | null;
  /** Project life in years; the run is refused without it. */
  lifetimeYears?: number | null;
  /** Fraction of stored energy lost per hour (0-1). */
  standingLoss?: number | null;
  /** Efficiency of charging and of discharging; absent = the square root of the round trip. */
  chargeEfficiency?: number | null;
  dischargeEfficiency?: number | null;
  /** Added to the price of energy bought, taken off the price of energy sold (currency per MWh). */
  buyAdder?: number | null;
  sellDeduction?: number | null;
  /** The store ends as full as it starts (absent = true). */
  cyclic?: boolean | null;
}

/** One size point of the ESS sweep. */
export interface EssSizeResult {
  sizeMW: number;
  energyMWh: number;
  arbitrageRevenue: number;
  annualisedCapex: number;
  npv: number;
  irr: number | null;
  paybackYears: number | null;
  annualArbitrageRevenue?: number;
  annualFixedOm?: number;
  annualMargin?: number;
  energyCapacityMWh?: number;
  chargedMWh?: number;
  throughputMWh?: number;
  equivalentFullCycles?: number;
  annualEquivalentFullCycles?: number;
  avgChargePrice?: number | null;
  avgDischargePrice?: number | null;
  priceSpread?: number | null;
}

/** ESS business-case result (DW3) — the size sweep + NPV-maximising size. */
export interface EssBusinessCaseResult {
  bus: string;
  maxHours: number;
  roundTripEfficiency: number;
  discountRate: number;
  /** null: no end of life. */
  lifetimeYears: number | null;
  currency: string;
  sizes: EssSizeResult[];
  bestSizeMW: number;
  bestNpv: number;
  /** Modelled window, in represented hours. */
  windowHours?: number;
  /** 8760 / windowHours. */
  annualisationFactor?: number;
  pathway?: boolean;
  /** Defaults or simplifications the backend applied (e.g. an assumed lifetime). */
  notes?: string[];
  standingLoss?: number;
}

/** One retire filter — generators whose `field` is in `values` (OR within). */
export interface AssetSwapFilter {
  field: string;
  values: string[];
}

/** Asset-swap / repowering what-if (DW2) — retire matched generators, add 1:1. */
export interface AssetSwapConfig {
  enabled: boolean;
  /** Which generators to retire — matched on ALL filters (carrier, company, …). */
  removeFilters: AssetSwapFilter[];
  addCarrier: string;
  /** Replacement cost when the target carrier isn't already in the model. */
  addCapitalCost: number | null;
  addMarginalCost: number | null;
  /** Replacement MW = retired MW × this ratio (renewables often need >1).
   *  With `sizeReplacement`, it is the ceiling rather than the built size. */
  replaceRatio: number | null;
  /** Let the optimiser size the replacement (extendable, capped at the ratio)
   *  instead of fixing it at retired MW × ratio. */
  sizeReplacement: boolean;
  /** Optional paired battery co-located with the replacement (0 = none). */
  addStorageMW: number | null;
  addStorageHours: number | null;
  addStorageCapexPerMW: number | null;
  /** The rest is optional: absent or null keeps what the study does without it. */
  /** Use the costs entered here also when the carrier is already in the model. */
  useEnteredCosts?: boolean | null;
  storageCarrier?: string | null;
  storageRoundTripEfficiency?: number | null;
  storageCyclic?: boolean | null;
  lifetimeYears?: number | null;
  paybackBasis?: 'operating' | 'margin' | null;
}

/** One side (before / after / delta) of the asset-swap comparison. */
export interface AssetSwapSide {
  systemCost: number;
  operatingCost: number;
  emissionsTonnes: number;
}

/** Asset-swap result (DW2) — before vs after a carrier swap. */
export interface AssetSwapResult {
  /** Human summary of the retire filters, e.g. "carrier ∈ {gas} · owner ∈ {Acme}". */
  removeSummary: string;
  removeFilters: AssetSwapFilter[];
  removedCount: number;
  addCarrier: string;
  replaceRatio: number;
  /** True when the LP sized the replacement (`addedCapacityMW` is an output). */
  sizedReplacement: boolean;
  addedStorageMW: number;
  currency: string;
  removedCapacityMW: number;
  /** Built MW — retired × ratio when fixed, the solved `p_nom_opt` when sized. */
  addedCapacityMW: number;
  /** retired MW × ratio: the fixed size, or the ceiling in sizing mode. */
  replacementCapMW: number;
  replacementCapex: number;
  replacementFirm: boolean;
  before: AssetSwapSide;
  after: AssetSwapSide;
  delta: AssetSwapSide;
  paybackYears: number | null;
  /** Where costs, profile and lifetime came from. */
  notes?: string[];
}

/** Bid-strategy simulator (Tier 2) + optimal-bid finder (Tier 3a). */
export interface BidStrategyConfig {
  enabled: boolean;
  /** `fixed` = simulate the given markup (Tier 2); `optimal` = sweep for the
   *  profit-maximising markup (Tier 3a). */
  mode: 'fixed' | 'optimal';
  /** Owner value whose offers to mark up (a value found in the owner column). */
  owner: string;
  /** `percent` = offer = cost×(1+markup); `absolute` = offer = cost+markup. */
  markupType: 'percent' | 'absolute';
  /** Fixed-mode markup: fraction for percent (0.5 = +50%), currency/MWh absolute. */
  markup: number | null;
  /** Optimal-mode: upper bound of the markup sweep. */
  maxMarkup: number | null;
  /** Optimal-mode: number of sweep steps. */
  steps: number | null;
  /** Optimal-mode: lower bound of the sweep (absent = 0); below 0 = offers below cost. */
  minMarkup?: number | null;
}

/** One side (baseline / strategic) of the bid-strategy comparison. */
export interface BidStrategySide {
  profit: number;
  revenue: number;
  energyMWh: number;
  capturePrice: number | null;
}

/** One point on the optimal-bid profit-vs-markup sweep. */
export interface OptimalBidPoint {
  markup: number;
  profit: number;
  energyMWh: number;
  systemAvgPrice: number | null;
}

/** Optimal-bid result (Tier 3a) — the profit-maximising markup + sweep curve. */
export interface OptimalBidResult {
  owner: string;
  markupType: 'percent' | 'absolute';
  currency: string;
  generatorCount: number;
  baselineProfit: number;
  optimalMarkup: number;
  optimalProfit: number;
  deltaProfit: number;
  curve: OptimalBidPoint[];
  /** Says when Settings → Limits cut the sweep. */
  notes?: string[];
}

/** Bid-strategy result — owner profit under a markup vs the price-taker baseline. */
export interface BidStrategyResult {
  owner: string;
  markupType: 'percent' | 'absolute';
  markup: number;
  currency: string;
  generatorCount: number;
  baseline: BidStrategySide;
  strategic: BidStrategySide;
  deltaProfit: number;
  systemAvgPrice: { baseline: number; strategic: number | null };
}

/** One MGA alternative — the system at one corner of the near-optimal space. */
export interface MgaAlternative {
  carrier: string;
  sense: 'min' | 'max';
  status: string;
  cost: number;
  /** cost / optimal cost (≈ 1 + slack at the budget boundary). */
  costRatio: number | null;
  capacityByCarrier: Record<string, number>;
}

/** MGA result block — the optimum plus its near-optimal corridor. */
export interface NearOptimalResult {
  slack: number;
  currency: string;
  optimum: { cost: number; capacityByCarrier: Record<string, number> };
  carriers: string[];
  alternatives: MgaAlternative[];
  droppedCarriers: string[];
}

/** Merchant / price-taker analysis (B1) — maximise one owner's profit against a
 *  price signal. Layered on top of a normal optimise run. */
export interface MerchantConfig {
  enabled: boolean;
  /** Owner value whose assets to analyse (a value found in the owner column). */
  owner: string;
  /** `lmp` = stage-1 system marginal price; `series` = exogenous user price. */
  /** Blank until the user chooses: a run asks for it. */
  priceSource: 'lmp' | 'series' | '';
  /** Flat price (run currency / MWh) used when priceSource = `series`. */
  flatPrice: number | null;
  /** Optional hourly price overriding `flatPrice` in series mode. */
  priceSeries?: number[];
}

/** One owner asset's merchant economics. */
export interface MerchantAsset {
  name: string;
  type: 'generator' | 'storage';
  bus: string;
  carrier: string;
  capacityMW: number;
  energyMWh: number;
  revenue: number;
  operatingCost: number;
  capex: number;
  profit: number;
  /** Time-weighted price the asset actually sold at (revenue / energy). */
  capturePrice: number | null;
}

/** One company's KPIs (F1) — its slice of the solved system. */
export interface CompanyKpi {
  company: string;
  capacityMW: number;
  energyMWh: number;
  /** Competitive-benchmark revenue (LMP × dispatch); null if no LMPs. */
  revenue: number | null;
  emissionsTonnes: number;
  generatorCount: number;
  storageCount: number;
}

/** Company / owner dimension (F1) — per-company KPIs grouped by owner tag. */
export interface CompanyBreakdownResult {
  ownerColumn: string;
  currency: string;
  companies: CompanyKpi[];
  /** Assets with no owner tag (not attributed to any company). */
  untaggedCount: number;
  /** Emissions (tCO2e) of assets with no owner: owners + this = the system total.
   *  Absent on runs stored before the server shipped it. */
  unassignedEmissionsTonnes?: number;
}

/** Optional debt assumptions (F2) for DSCR. Gearing 0 = all-equity. */
export interface FinanceConfig {
  /** Debt share of overnight capex (0–1). */
  gearing: number | null;
  /** Debt interest rate (fraction). */
  interestRate: number | null;
  /** Debt tenor (years). */
  tenorYears: number | null;
  /** The rest is optional: absent or null keeps what the studies do without it. */
  /** Hours a window total is made yearly with (absent = 8760). */
  hoursPerYear?: number | null;
  /** Lifetime of assets that state none (absent = 25). */
  defaultLifetimeYears?: number | null;
  taxRate?: number | null;
  /** Straight-line depreciation (absent = the lifetime). */
  depreciationYears?: number | null;
  taxLosses?: 'carry' | 'refund' | 'lost' | null;
  /** Yearly change of the margin; below 0 = degradation. */
  marginGrowth?: number | null;
  salvageShare?: number | null;
  /** Invest each asset in its build_year instead of all in year 0. */
  byBuildYear?: boolean | null;
  repayment?: 'annuity' | 'equal' | 'bullet' | 'sculpted' | null;
  graceYears?: number | null;
  balloonShare?: number | null;
  /** Column of the generators sheet with a contract price per MWh. */
  priceColumn?: string | null;
  /** Column of the unit sheets with another yearly income. */
  incomeColumn?: string | null;
}

/** One company's project-finance metrics (F2). */
export interface CompanyFinanceEntry {
  company: string;
  overnightCapex: number;
  annualMargin: number;
  horizonYears: number;
  npv: number;
  /** Internal rate of return (fraction); null if not bracketable. */
  irr: number | null;
  paybackYears: number | null;
  discountedPaybackYears: number | null;
  /** Debt-service coverage ratio; null when no debt is configured. */
  dscr: number | null;
}

/** Company-level financial model (F2) — NPV/IRR/payback/DSCR per owner. */
export interface CompanyFinanceResult {
  ownerColumn: string;
  currency: string;
  discountRate: number;
  companies: CompanyFinanceEntry[];
  /** Says when Settings → Limits cut the cash flows. */
  notes?: string[];
}

/** One company's annual P&L line items (consolidated F1+F2 statement). */
export interface CompanyStatementEntry {
  company: string;
  revenue: number;
  energyMWh: number;
  carbonCost: number;
  /** Income in the capacity market; absent in a run without one. */
  capacityIncome?: number;
  /** Income for holding reserve; absent in a run without a reserve price. */
  reserveIncome?: number;
  /** Yearly income stated in a column of the model (`financeConfig.incomeColumn`). */
  otherIncome?: number;
  /** Other pollutants and abatement equipment; absent in runs stored before they existed. */
  pollutantCost?: number;
  fuelVomCost: number;
  variableCost: number;
  grossMargin: number;
  capexAnnual: number;
  ebit: number;
  interest: number;
  netMargin: number;
  emissionsTonnes: number;
}

/** Resource adequacy (A1 ensemble + A2 LOLE) — reliability under renewable variability. */
export interface AdequacyResult {
  members: number;
  variability: number;
  firmCapacityMW: number;
  renewableCapacityMW: number;
  peakLoadMW: number;
  /** Loss-of-load expectation (h/yr). "1 day in 10 years" ≈ 2.4 h/yr. */
  lole: number;
  /** Expected energy not served (MWh/yr). */
  eens: number;
  worstPeriods: { snapshot: number; lolp: number; meanShortfallMW: number }[];
  band: { timestamp: string; load: number; p10: number; p50: number; p90: number }[];
  notes?: string[];
}

/** Consolidated per-company annual P&L statement (revenue → … → net margin). */
export interface CompanyStatementResult {
  ownerColumn: string;
  currency: string;
  carbonPrice: number;
  /** Carbon cost over priced emissions: the price as the emissions met it. */
  carbonPriceByEmissions?: number | null;
  notes?: string[];
  companies: CompanyStatementEntry[];
  totals: Omit<CompanyStatementEntry, 'company'>;
  /** Annualised emissions (tCO2e/yr) not attributed to any owner: owners + this = system total. */
  unassignedEmissionsTonnes?: number;
}

/** Merchant result block — one owner's profit against the price signal. */
export interface MerchantResult {
  owner: string;
  ownerColumn: string;
  priceSource: 'lmp' | 'series';
  currency: string;
  priceStats: { mean: number | null; min: number | null; max: number | null };
  assets: MerchantAsset[];
  totals: {
    revenue: number;
    operatingCost: number;
    capex: number;
    profit: number;
    energyMWh: number;
  };
}

export interface ContingencyEntry {
  /** Name of the outaged passive branch. */
  outage: string;
  /** Worst post-outage loading (%) on any remaining branch. */
  worstLoadingPct: number;
  /** Which branch hit that worst loading (null if none). */
  worstBranch: string | null;
  overloadCount: number;
}

export interface ContingencyResult {
  snapshot: string;
  secure: boolean;
  baseMaxLoadingPct: number;
  outagesTested: number;
  insecureCount: number;
  contingencies: ContingencyEntry[];
  error: string | null;
  currency: string;
}

/** Mean reserve MW held by one carrier (present only when reserve co-optimization ran). */
export interface ReserveCarrierEntry {
  label: string;
  value: number;
  color?: string;
}

/** Per-generator mean reserve holding (present only when reserve co-optimization ran). */
export interface ReserveGeneratorEntry {
  name: string;
  carrier: string;
  meanReserveMw: number;
  meanReservePriceRevenue: number;
}

/** What the run decided to keep and to retire. MW; currency per year. */
export interface RetirementClosing {
  component: string; name: string; carrier: string; mw: number;
  /** Calendar year; null: the run covers more than one. */
  year: number | null;
  /** `economics`: chosen by the run. `age`: build_year + lifetime is reached. */
  rule: 'economics' | 'age' | 'stated';
  fixedCostPerMwYear: number;
  /** Currency per year. */
  fixedCostEnds: number;
}

export interface RetirementResult {
  rows: {
    component: string; name: string; carrier: string; beforeMw: number; keptMw: number; retiredMw: number; minimumMw: number; unitMw: number | null;
    fixedCostPerMwYear: number; costColumn: string; fixedCostKept: number; fixedCostSaved: number; sunkCostPerYear: number;
  }[];
  left: { component: string; name: string; reason: string }[];
  years: number;
  wholeUnits: boolean;
  totals: { beforeMw: number; keptMw: number; retiredMw: number; fixedCostKept: number; fixedCostSaved: number; sunkCostPerYear: number };
  note: string;
  /** `LT`: decided by the LT stage of the chain this run belongs to. */
  from: string | null;
  /** One entry per closing; a run stored before it was kept has none. */
  closings?: RetirementClosing[];
}

/** One offer of a procurement run. MW, MWh and amounts of the hours the run stands for. */
export interface ProcurementOfferResult {
  offer: string; seller: string; kind: string; structure: string; signed: boolean; renewable: boolean;
  mw: number; maxMw: number; energyMwh: number; resoldMwh: number; unusedMwh: number; settlement: number; cost: number;
  /** Certificates bought [MWh], of an offer of the kind certificate; `energy`: power or gas. */
  certificatesMwh?: number; energy?: string;
  /** The size is the least of this plan, and a larger one up to this costs the same [MW]; null = the size is decided by the cost. */
  sameCostUpToMw?: number | null;
  /** The price (of the column `takenAtColumn`) at which an offer that is not taken would be; null with the reason. */
  takenAt: number | null; takenAtColumn: string; takenAtReason: string | null;
  /** First and last year of the contract, and the last year it counts for, as a period counts whole; null where nothing says anything about years or it has no end. */
  start?: number | null; end?: number | null; countedFrom?: number | null; countedTo?: number | null; inForce?: boolean;
}
export interface ProcurementBillLine {
  source: string; name: string; line: string; quantity: number | null; unit: string; cost: number;
  /** What the line is: its tier, or what a levy is taken on. */
  note?: string;
}
/** A tariff the site could be under, solved again with it. `more`: its total above that of the chosen one; null with the reason when it has no plan. */
export interface ProcurementTariffResult {
  tariff: string; energy?: string; chosen: boolean; bill: ProcurementBillLine[] | null; billTotal: number | null; total: number | null; more: number | null; reason: string;
}
/** The power of a demand line that is paid in a month. `share`: part of the month in the run; `because`: what sets it, where it is not the peak of the month. */
export interface ProcurementDemandResult {
  year?: number | null;
  /** `of`: the power that counts, that of the `tariff` or all through the `meter`. */
  tariff?: string; energy?: string; of?: string; line: string; basis: string; month: string; share: number; peakMw: number; peakAt: string | null; billedMw: number; because: string; cost: number;
}
/** A renewable target. Shares are parts of the power the site uses; null where it uses none. */
export interface ProcurementTargetResult {
  year?: number | null;
  target: string; share: number; matching: string; counts: string[]; shortfallPrice: number | null; usedMwh: number; dueMwh: number; renewableMwh: number; certificatesMwh: number;
  shortfallMwh: number; shortfallCost: number; reached: number | null; shareYear: number | null; shareMonth: number | null; shareHour: number | null;
  months: { month: string; usedMwh: number; renewableMwh: number; certificatesMwh: number; share: number | null; hourShare: number | null }[];
  hoursOfDay: { hour: number; usedMwh: number; share: number | null }[];
}
/** A program that pays own equipment. Payments are above 0 when the site gets them; `how`: how its calls are in the run. */
export interface ProcurementProgramResult {
  year?: number | null;
  program: string; mw: number; availablePayment: number; deliveredMwh: number; deliveredPayment: number; missedMwh: number; penalty: number; income: number; calls: number;
  callableHours: number; readyHours: number; equipment: { name: string; readyMw: number; deliveredMwh: number }[]; how: string;
}
export type ProcurementFigures = Record<'powerMwh' | 'gasMwh' | 'powerBill' | 'gasBill' | 'equipment' | 'total' | 'tonnes', number | null>;
export interface ProcurementEquipmentResult {
  component: string; name: string; carrier: string; chosen: boolean; size: number | null; unit: string; fixedCost: number; runningCost: number; cost: number; energyMwh: number | null;
  sameCostAbove?: boolean; sameCostUpTo?: number | null; standsFrom?: number | null; standsTo?: number | null;
}
/** A modelled year and the last one it stands for. `weight`: what its costs count in the present value; `stands`: its years. */
export interface ProcurementYearResult {
  year: number; to: number; weight: number; stands: number; offers: ProcurementOfferResult[]; bill: ProcurementBillLine[]; billTotal: number;
  equipment: ProcurementEquipmentResult[]; equipmentTotal: number; total: number; targets: ProcurementTargetResult[];
}
export interface ProcurementSiteResult {
  site: string; meter: string; demandMwh: number; boughtMwh: number; renewableMwh: number; unservedMwh: number;
  offers: ProcurementOfferResult[];
  bill: ProcurementBillLine[];
  tariff: string; tariffs: ProcurementTariffResult[]; demand: ProcurementDemandResult[];
  billTotal: number;
  equipment: ProcurementEquipmentResult[];
  equipmentTotal: number; total: number; undiscounted?: number;
  /** Each modelled year of a run with several; its costs are those of one year, not discounted. */
  years?: ProcurementYearResult[];
  averageCost: number | null; notes: string[];
  targets?: ProcurementTargetResult[]; programs?: ProcurementProgramResult[];
  /** Energy used on buses of another carrier, such as heat; the two bills; CO2 where the carriers say it. Runs before them have none. */
  otherDemand?: { carrier: string; mwh: number }[]; gasMwh?: number; gasTariff?: string; bills?: { power: number; gas: number };
  emissions?: { tonnes: number | null; missing: string[] } | null;
  /** A site with gas: the plan against the equipment that stands today. */
  compared?: { today?: ProcurementFigures; plan?: ProcurementFigures; change?: ProcurementFigures; reason: string } | null;
}
/** The cost of a mix of contracts in the scenarios. `planned`: its cost at the expected prices; null with the reason when there is no such mix. */
export interface ProcurementMix {
  weight?: number | null; most?: number | null; offers: { offer: string; mw: number; start?: number | null; energyMwh?: number }[];
  expected: number | null; cvar: number | null; best: number | null; worst: number | null; planned: number | null; reason: string;
}
export interface ProcurementRiskResult {
  name: string; cvarLevel: number; drawn: number; stated: string[]; seed: number | null; blockHours: number | null; draws: string | null;
  plan: ProcurementMix; mixes: ProcurementMix[]; scenarios: { scenario: string; cost: number }[];
  offers: { offer: string; planned: number; expected: number; cvar: number; best: number; worst: number }[]; notes: string[];
}
export interface ProcurementPlanResult {
  definition: string; sites: ProcurementSiteResult[]; total: number; undiscounted?: number; hours: number; years: number; notes: string[];
  /** Only with a risk row; runs before it have none. */
  risk?: ProcurementRiskResult | null;
}

/** The capacity market of a run. MW; prices in currency per MW and year. */
export interface CapacityMarketResult {
  mode: 'clearing' | 'fixed';
  requirementType: 'peak' | 'mw' | 'target' | null;
  price: number | null;
  priceReason: string | null;
  peakMw: number | null;
  marginPct: number | null;
  requirementMw: number | null;
  creditedMw: number;
  shortfallMw: number;
  shortfallPrice: number | null;
  shortfallCostRun: number;
  years: number;
  rows: {
    component: string; name: string; carrier: string; capacityMw: number; credit: number; creditPerMw: number; creditedMw: number; sized: boolean;
    incomePerYear: number | null; incomeRun: number | null;
  }[];
  left: { component: string; name: string; reason: string }[];
  paidPerYear: number | null;
  paidRun: number | null;
  from: string | null;
}

/** Backend result block for operating-reserve co-optimization. */
/** What two solves of the same rows, day-ahead and real time, cost and paid (backend/market/market/day_ahead/results.py). */
export interface DayAheadResult {
  rows: number;
  realTimeSolves: number;
  /** False: the on/off problems were not solved again for their prices, so no settlement. */
  priced: boolean;
  stopped: string | null;
  slowUnits: { component: string; name: string }[];
  fastUnits: { component: string; name: string }[];
  /** Times real time had to give up the day-ahead state of a unit. */
  released: { time: string; component: string; name: string }[];
  /** Limits that no solution kept with the actual values; the amount is in the unit of the limit. Missing in runs made before it. */
  missedLimits?: { time: string; limit: string; amount: number }[];
  cost: {
    dayAhead: number; realTime: number; difference: number;
    operatingDayAhead: number; operatingRealTime: number;
    sheddingDayAhead: number; sheddingRealTime: number;
    reserveDayAhead: number; reserveRealTime: number;
  };
  shedMwh: { dayAhead: number; realTime: number };
  forecast: Record<'load' | 'renewable', { forecastMwh: number; actualMwh: number; biasMw: number; meanAbsoluteErrorMw: number; largestErrorMw: number }>;
  reserve: { name: string; requirementMw: number; shortMwh: number; averagePrice: number | null }[];
  reserveHeldPct: number;
  assets: {
    component: string; name: string; carrier: string; shedding: boolean;
    dayAheadMwh: number; realTimeMwh: number; upMwh: number; downMwh: number;
    dayAheadRevenue: number | null; realTimeRevenue: number | null; reserveRevenue: number; revenue: number | null;
  }[];
  series: {
    snapshot: string; loadForecast: number; load: number; renewableForecast: number; renewable: number;
    priceDayAhead: number | null; priceRealTime: number | null;
  }[];
}

export interface ReserveResult {
  enabled: boolean;
  requirementType: string;
  requirementMwSeries: ValuePoint[];
  providedMwSeries: ValuePoint[];
  /** Reserve shadow price (currency/MW) per snapshot — empty for MILP runs (no duals). */
  priceSeries: ValuePoint[];
  byCarrier: ReserveCarrierEntry[];
  byGenerator: ReserveGeneratorEntry[];
  summary: { label: string; value: string; detail?: string }[];
  scarcityHours: number;
  /** The penalty price of the run; null (and no figures below) when the requirement had to hold. Absent in older runs. */
  shortfallPrice?: number | null;
  /** Missing reserve (MW) per snapshot. */
  shortfallMwSeries?: ValuePoint[];
  shortfallMwh?: number | null;
  shortfallHours?: number | null;
  shortfallCost?: number | null;
  note: string | null;
  /** Only in a run with more than one product: what this one is, and the others. */
  name?: string;
  direction?: 'up' | 'down';
  responseMinutes?: number | null;
  /** Hourly reserve per unit: output series generators-<series>. */
  series?: string;
  products?: ReserveResult[];
  /** Only by region: the block has the sums and no price, `regions` the same block for each region. */
  regionColumn?: string;
  regions?: ReserveRegionResult[];
  sharing?: { from: string; to: string; mostMw: number; meanMw: number; maxMw: number }[];
}

export interface ReserveRegionResult extends ReserveResult {
  name: string;
  /** false: no requirement; its units hold for others only. */
  asks: boolean;
  /** MW held elsewhere for this region, MW held here for others, and what a MW held here is paid per hour. Empty in a run read back from its series. */
  receivedMwSeries: ValuePoint[];
  lentMwSeries: ValuePoint[];
  heldPriceSeries: ValuePoint[];
}

/** P50/P90/P95/mean/max across the Monte-Carlo ensemble for one metric. */
export interface OutageMcDistribution {
  p50: number;
  p90: number;
  p95: number;
  mean: number;
  max: number;
}

/** Backend result block for the thermal forced-outage Monte-Carlo reliability run. */
export interface OutageMcResult {
  enabled: boolean;
  nMembers: number;
  seed: number;
  loleDistribution: OutageMcDistribution;
  eueDistribution: OutageMcDistribution;
  /** Per-snapshot loss-of-load probability across the ensemble. */
  lolpSeries: ValuePoint[];
  byCarrierLostLoad: { label: string; value: number; color?: string }[];
  eueHistogram: { bin: number; count: number }[];
  summary: { label: string; value: string; detail?: string }[];
  note: string | null;
}

/** One stress driver's realized effect across the correlated Monte-Carlo ensemble. */
export interface CorrelatedDriverEntry {
  driver: string;
  meanMultiplier: number;
  p95Multiplier: number;
}

/** Backend result block for the correlated multi-driver Monte-Carlo reliability run. */
export interface CorrelatedSamplingResult {
  enabled: boolean;
  nMembers: number;
  seed: number;
  loleDistribution: OutageMcDistribution;
  eueDistribution: OutageMcDistribution;
  driverSummary: CorrelatedDriverEntry[];
  eueHistogram: { bin: number; count: number }[];
  summary: { label: string; value: string; detail?: string }[];
  note: string | null;
}

/** Backend result block for timestep-weighted ramp-rate limits. */
export interface RampResult {
  enabled: boolean;
  /** Snapshots where at least one unit's ramp constraint was binding. */
  bindingHours: number;
  byCarrier: { label: string; value: number; color?: string }[];
  summary: { label: string; value: string; detail?: string }[];
  note: string | null;
}

/** One resource's ELCC evaluation — nameplate vs the firm capacity it can
 *  replace at equal reliability (LOLE). */
export interface ElccCarrierEntry {
  carrier: string;
  nameplateMw: number;
  elccMw: number;
  elccPct: number;
  color?: string;
}

/** Backend result block for the ELCC / capacity-credit study. */
export interface ElccResult {
  enabled: boolean;
  nMembers: number;
  seed: number;
  byCarrier: ElccCarrierEntry[];
  baselineLoleHrs: number;
  summary: { label: string; value: string; detail?: string }[];
  note: string | null;
}

/** One point on the convergence trace — the running metric estimate and its
 *  standard error after a given number of Monte-Carlo members. */
export interface ConvergenceTracePoint {
  members: number;
  estimate: number;
  se: number;
}

/** One planned-maintenance placement — a unit taken offline for a scheduled
 *  window chosen to fall in a low-load period. */
export interface MaintenanceScheduleEntry {
  unit: string;
  carrier: string;
  startLabel: string;
  weeks: number;
}

/** Maintenance-placement block folded into the convergence-controlled sampling
 *  result when maintenance scheduling was enabled. */
export interface ConvergenceMaintenance {
  enabled: boolean;
  schedule: MaintenanceScheduleEntry[];
  summary: { label: string; value: string; detail?: string }[];
}

/** Backend result block for the convergence-controlled sampling + maintenance
 *  placement reliability study. */
export interface ConvergenceResult {
  enabled: boolean;
  targetMetric: string;
  tolerance: number;
  achievedMembers: number;
  converged: boolean;
  estimate: number;
  ciLow: number;
  ciHigh: number;
  unit: string;
  trace: ConvergenceTracePoint[];
  maintenance: ConvergenceMaintenance | null;
  summary: { label: string; value: string; detail?: string }[];
  note: string | null;
}

/** One bus's LMP decomposed into an energy component and a congestion
 *  premium, plus the load-weighted congestion cost at that bus. */
export interface LmpBusRow {
  bus: string;
  meanLmp: number;
  energy: number;
  congestion: number;
  loadMwh: number;
  congestionCost: number;
}

/** One congested line/link — congestion rent, hours bound, and utilization. */
export interface LmpLineRow {
  name: string;
  kind: 'line' | 'link';
  from: string;
  to: string;
  congestionRent: number;
  hoursCongested: number;
  meanAbsFlow: number;
  sNom: number;
  utilizationPct: number;
}

/** System-level energy price vs mean LMP and total congestion rent, per
 *  snapshot. */
export interface LmpSeries {
  snapshots: string[];
  energy: number[];
  meanLmp: number[];
  congestionRent: number[];
}

/** Backend result block for LMP decomposition — energy vs congestion split
 *  per bus, congestion rent per line/link. */
export interface LmpDecompositionResult {
  enabled: boolean;
  referenceMode: string;
  referenceBus: string | null;
  currency: string;
  unit: string;
  buses: LmpBusRow[];
  lines: LmpLineRow[];
  totals: {
    congestionRent: number;
    energyPrice: number;
    meanLmp: number;
    congestionCharge: number;
    windowHours: number;
  };
  series: LmpSeries | null;
  summary: { label: string; value: string; detail?: string }[];
  note: string;
}

export interface StochasticScenarioResult {
  name: string;
  weight: number;
  overrideCount: number;
  totalEnergyMwh: number;
  totalEmissionsTco2: number;
  totalOperatingCost: number;
  totalOperatingCostFormatted: string;
  loadShedEnergyMwh: number;
}

export interface StochasticResult {
  enabled: boolean;
  representativeScenario: string;
  scenarios: StochasticScenarioResult[];
}

export interface ScenarioPreset {
  id: string;
  label: string;
  notes: string;
  snapshotStart: number;
  /** Exclusive. `null`: not stated, the run goes to the last snapshot of its model. */
  snapshotEnd: number | null;
  snapshotWeight: number;
  carbonPrice: number | null;
  carbonPriceSchedule: CarbonPriceScheduleEntry[];
  discountRate: number | null;
  forceLp: boolean;
  /** Load shedding and its cost; null = not stated, the run takes the setting of the project. */
  enableLoadShedding: boolean | null;
  loadSheddingCost: number | null;
  pathwayConfig: PathwayConfig;
  rollingConfig: RollingHorizonConfig;
  samplingConfig: SamplingConfig;
  // Stochastic + SCLOPF are part of the preset so applying a scenario restores
  // the FULL run configuration (they were silently dropped before). customDsl
  // is deliberately NOT here — it persists in the model workbook sheet
  // RAGNAROK_CustomDSL, not per preset.
  stochasticConfig: StochasticConfig;
  securityConstrainedConfig: SecurityConstrainedConfig;
  reserveConfig: ReserveConfig;
  dayAheadConfig: DayAheadConfig;
  retirementConfig: RetirementConfig;
  capacityMarketConfig: CapacityMarketConfig;
  procurementConfig: ProcurementConfig;
  outageMcConfig: OutageMcConfig;
  correlatedSamplingConfig: CorrelatedSamplingConfig;
  elccConfig: ElccConfig;
  convergenceConfig: ConvergenceConfig;
  lmpDecompositionConfig: LmpDecompositionConfig;
  rampConfig: RampConfig;
  powerFlowConfig: PowerFlowConfig;
  marketSimConfig?: MarketSimConfig;
  contingencyConfig: ContingencyConfig;
  mgaConfig: MgaConfig;
  merchantConfig: MerchantConfig;
  bidStrategyConfig: BidStrategyConfig;
  assetSwapConfig: AssetSwapConfig;
  essConfig: EssConfig;
  ppaConfig: PpaConfig;
  demandResponseConfig: DemandResponseConfig;
  /** Model column holding the owner/company tag (F1 + B1). Default `owner`. */
  ownerColumn: string;
  /** Optional debt assumptions for company finance DSCR (F2). */
  financeConfig: FinanceConfig;
  constraints: CustomConstraint[];
  /** Per-scenario model cell patches (e.g. generator p_nom) so scenarios can
   *  differ in capacity/model, not just settings. Applied server-side to the
   *  run's model snapshot at submit; empty by default. */
  modelOverrides: ModelOverride[];
}

/** One model cell patch: set ``sheet[name].column = value`` for a run. */
export interface ModelOverride {
  sheet: string;
  name: string;
  column: string;
  value: string | number | boolean;
}

export interface ScenarioCatalog {
  activeScenarioId: string | null;
  scenarios: ScenarioPreset[];
}

export interface ProjectRunState {
  snapshotStart: number;
  snapshotEnd: number;
  snapshotWeight: number;
  carbonPrice: number;
  forceLp: boolean;
  activeScenarioId: string | null;
}

export interface ProjectImportProvenance {
  exportedAt: string;
  exportedFilename: string;
  schemaCommitSha: string;
  schemaGeneratedAt: string;
  importedFromFilename: string | null;
  importedAt: string | null;
}

export interface PathwayPeriodSummary {
  period: number;
  snapshotCount: number;
  modeledHours: number;
  totalDispatch: number;
  totalEmissions: number;
  averagePrice: number;
  peakLoad: number;
  objectiveWeight: number;
  yearsWeight: number;
  /** Generator MW active in the period (build year / lifetime applied); absent in runs stored before it was served. */
  installedCapacityMw?: number | null;
  /** Storage-unit MW active in the period. */
  storageCapacityMw?: number | null;
  /** Annuity of the extendable assets active in the period, before the investment-period weighting. */
  capexAnnual?: number | null;
}

/** One row of the annual-budgets module's table (`result.annualBudgets`): what it wrote into PyPSA. */
export interface AnnualBudgetEntry {
  component: string;
  name: string;
  attribute: string;
  /** The per-year figure that was typed. */
  annual: number;
  /** Equivalent years of the horizon the total spans. */
  horizonYears: number;
  /** The horizon total written into the PyPSA column. */
  value: number;
  scope: string;
}

// ── Result types ──────────────────────────────────────────────────────────────

export interface SummaryItem {
  label: string;
  value: string;
  detail: string;
}

export interface SeriesPoint {
  label: string;
  timestamp: string;
  values: Record<string, number>;
  total?: number;
  period?: number | null;
}

export interface ValuePoint {
  label: string;
  timestamp?: string;
  value: number;
  period?: number | null;
}

export interface StoragePoint {
  label: string;
  timestamp: string;
  charge: number;
  discharge: number;
  state: number;
  period?: number | null;
}

export interface MixItem {
  label: string;
  value: number;
  color: string;
}

export interface GeneratorDetail {
  name: string;
  carrier: string;
  color?: string;
  bus: string;
  summary: SummaryItem[];
  outputSeries: Array<{ label: string; timestamp: string; output: number }>;
  emissionsSeries: Array<{ label: string; timestamp: string; emissions: number }>;
  availableSeries: Array<{ label: string; timestamp: string; available: number }>;
  curtailmentSeries: Array<{ label: string; timestamp: string; curtailment: number }>;
  /** PyPSA's weighted totals of this generator (n.statistics under the run's snapshot weightings); absent when the
   *  run stores no outputs to ask PyPSA about. The `summary` Energy / Operating cost / Emissions lines show them. */
  totals?: { energyMwh: number; operatingCost: number; carbonCost: number; pollutantCost?: number; emissionsTco2: number; curtailmentMwh: number };
}

export interface BusDetail {
  name: string;
  /** Mean marginal price over the snapshots (currency/MWh), computed by the server. */
  averageSmp: number;
  summary: SummaryItem[];
  netSeries: Array<{
    label: string;
    timestamp: string;
    load: number;
    generation: number;
    smp: number;
    emissions: number;
    v_mag_pu: number;
    v_ang: number;
  }>;
  hasVoltageMagnitude: boolean;
  hasVoltageAngle: boolean;
  carrierMix: MixItem[];
}

export interface StorageUnitDetail {
  name: string;
  bus: string;
  summary: SummaryItem[];
  dispatchSeries: Array<{ label: string; timestamp: string; dispatch: number }>;
  chargeSeries: Array<{ label: string; timestamp: string; charge: number }>;
  dischargeSeries: Array<{ label: string; timestamp: string; discharge: number }>;
  stateSeries: Array<{ label: string; timestamp: string; state: number }>;
}

export interface StoreDetail {
  name: string;
  bus: string;
  summary: SummaryItem[];
  energySeries: Array<{ label: string; timestamp: string; energy: number }>;
  powerSeries: Array<{ label: string; timestamp: string; power: number }>;
}

export interface BranchDetail {
  name: string;
  component: string;
  bus0: string;
  bus1: string;
  summary: SummaryItem[];
  flowSeries: Array<{ label: string; timestamp: string; p0: number; p1: number }>;
  loadingSeries: Array<{ label: string; timestamp: string; loading: number }>;
  lossesSeries: Array<{ label: string; timestamp: string; losses: number }>;
}

export interface ProcessDetail {
  name: string;
  carrier: string;
  color?: string;
  bus0: string;
  bus1: string;
  summary: SummaryItem[];
  /** Power drawn from bus0 (MW). Positive = into the process. */
  p0Series: Array<{ label: string; timestamp: string; p0: number }>;
  /** Power delivered to bus1 (MW). Positive = out of the process. */
  p1Series: Array<{ label: string; timestamp: string; p1: number }>;
  /** Net throughput |p0| (MW), used as the primary timeline. */
  throughputSeries: Array<{ label: string; timestamp: string; throughput: number }>;
}

export interface ShuntImpedanceDetail {
  name: string;
  bus: string;
  summary: SummaryItem[];
  /** Active power consumed by the shunt (MW). */
  pSeries: Array<{ label: string; timestamp: string; p: number }>;
  /** Reactive power consumed by the shunt (MVar). */
  qSeries: Array<{ label: string; timestamp: string; q: number }>;
}

// ── Emissions breakdown types ─────────────────────────────────────────────────

export interface GeneratorEmission {
  name: string;
  carrier: string;
  bus: string;
  energy_mwh: number;
  emissions_tco2: number;
  intensity_kg_mwh: number;  // kg CO₂e/MWh
}

export interface CarrierEmission {
  carrier: string;
  energy_mwh: number;
  emissions_tco2: number;
  intensity_kg_mwh: number;  // kg CO₂e/MWh
}

export interface EmissionsBreakdown {
  byGenerator: GeneratorEmission[];
  byCarrier: CarrierEmission[];
}

/** One fuel contract in one year of a run (backend/market/market/fuel/contract_solve.py). Quantities in MWh of fuel, prices per MWh of fuel. */
export interface FuelContractResult {
  name: string; carrier: string; year: number | null;
  price: number; transportPrice: number; unusedPrice: number | null; beyond: 'spot' | 'none';
  /** Null: no maximum / no take-or-pay. */
  quantity: number | null; takeOrPay: number | null;
  taken: number; unused: number; binding: boolean;
  fuelCost: number; transportCost: number; takeOrPayCost: number; cost: number;
  /** What one more MWh of contract fuel saves; null when the run has no single price (rolling windows, unit commitment). */
  shadowPrice: number | null; shadowPriceWindows: { start: string; end: string; price: number }[];
  /** What one MWh of take-or-pay less saves. */
  takePrice: number | null; takePriceWindows: { start: string; end: string; price: number }[];
}

export interface FuelContractResults {
  definition: string;
  contracts: FuelContractResult[];
  fuels: {
    carrier: string; year: number | null; burnt: number; fromContracts: number; spot: number; spotCost: number; contractCost: number;
    takeOrPayCost: number; cost: number; atMarketPrice: number; averagePrice: number | null;
  }[];
  /** False when the run stopped before its last window. */
  complete: boolean;
}

/** One pollutant of a run (backend/market/policy/carbon/emissions/report.py). Masses in tonnes, cost in the currency of the run. */
export interface PollutantResult {
  name: string;
  tonnes: number;
  /** Tonnes taken out by abatement equipment. */
  removed: number;
  cost: number;
  byGenerator: { name: string; carrier: string; bus: string; tonnes: number; removed: number; cost: number; energyMwh: number; kgPerMwh: number | null }[];
  byCarrier: { carrier: string; tonnes: number; removed: number; cost: number; energyMwh: number }[];
  /** Generators without a factor, so of unknown emission; null for CO2. */
  notCounted: { name: string; carrier: string }[] | null;
  limits: {
    name: string; year: number | null; limit: number; used: number; binding: boolean;
    /** Currency per t; null when the run has no single price (rolling windows, unit commitment). */
    shadowPrice: number | null;
    windows: { start: string; end: string; price: number }[];
  }[];
}

export interface PollutantResults {
  definition: string;
  /** CO2 first. */
  pollutants: PollutantResult[];
  abatement: {
    equipment: string; carrier?: string; generator?: string; generators: string[]; removal: Record<string, number>;
    variableCost: number | null; efficiencyLoss: number | null; energyMwh: number; cost: number;
  }[];
}

// ── Per-carrier energy balance (M1 — sector coupling) ──────────────────────────
export type EnergyBalanceFlowKind = 'generation' | 'load' | 'conversion' | 'storage';

export interface EnergyBalanceFlow {
  label: string;
  energyMWh: number;
  kind: EnergyBalanceFlowKind;
}

export interface EnergyBalanceCarrier {
  carrier: string;
  supplyMWh: number;
  demandMWh: number;
  sources: EnergyBalanceFlow[];
  sinks: EnergyBalanceFlow[];
}

export interface EnergyBalanceResult {
  carriers: EnergyBalanceCarrier[];
}

// ── Market analysis types ─────────────────────────────────────────────────────

export interface MeritOrderEntry {
  name: string;
  carrier: string;
  bus: string;
  marginal_cost: number;
  p_nom: number;
  cumulative_mw: number;
  color: string;
}

export interface Co2Shadow {
  found: boolean;
  constraint_name: string | null;
  shadow_price: number;
  explicit_price: number;
  cap_ktco2: number | null;
  /** Unit of the cap as emitted by the backend; may be "". */
  cap_unit?: string;
  status: 'binding' | 'slack' | 'none';
  note: string;
}

// ── Asset economics (F0 — revenue / margin / capex recovery) ──────────────────
// Competitive-benchmark profit read out of the cost-min solve (no extra solve):
// under the least-cost LP, optimal dispatch is the perfectly-competitive
// profit-max equilibrium. Money columns are on the modeled-horizon basis;
// `recoveryPct` is scale-invariant. Backend-provided (see market.py) and
// server-provided in every result (solve, stored/light view, pathway period view,
// result import): the browser derives none of it.

/** One entry of `RunResults.metricDefinitions`. */
export interface MetricDefinition {
  unit: string;
  definition: string;
}

/** `POST /api/import/project/load` response. `runName` names the run the server stored
 *  for a file that carries solved results (then `result` is `{}`: read the run); null for
 *  an inputs-only file. `conversation` is the package's embedded agent chat sidecar
 *  (`{events, model, autonomy}`), null without one. */
export interface ProjectLoadResponse {
  model?: WorkbookModel;
  scenario?: { constraints?: CustomConstraint[]; carbonPrice?: number; discountRate?: number; carbonPriceSchedule?: CarbonPriceScheduleEntry[] };
  options?: { snapshotStart?: number; snapshotEnd?: number; snapshotWeight?: number; carbonPriceSchedule?: CarbonPriceScheduleEntry[] };
  result?: RunResults;
  runName?: string | null;
  conversation: Record<string, unknown> | null;
  filename?: string;
  /** What of the file was not read into the model. */
  notes?: string[];
  /** An OLD project (no ragnarok_schema_version) whose overnight `capital_cost` the server moved to `overnight_cost`
   *  before returning `model`; null when nothing needed converting. */
  costBasisMigration?: import('app/session/api/session').CostBasisMigration | null;
}

export interface GeneratorEconomicsEntry {
  name: string;
  carrier: string;
  bus: string;
  color: string;
  energyMwh: number;
  capacityMw: number;
  revenue: number;
  variableCost: number;
  grossMargin: number;
  /** Volume-weighted average price captured (currency/MWh); null when no energy. */
  capturePrice: number | null;
  /** n.statistics.capacity_factor (p.u., 0-1): mean |p| / capacity over the
   *  periods the asset exists in; null when it has no capacity. Absent on runs
   *  stored before the server shipped it. */
  capacityFactor?: number | null;
  fixedCostAnnual: number;
  fixedCostHorizon: number;
  netHorizon: number;
  /** 100·grossMargin / fixedCostHorizon; null when there is no fixed cost. */
  recoveryPct: number | null;
}

export interface StorageEconomicsEntry {
  name: string;
  carrier: string;
  bus: string;
  color: string;
  energyDischargedMwh: number;
  energyChargedMwh: number;
  capacityMw: number;
  revenue: number;
  variableCost: number;
  grossMargin: number;
  fixedCostAnnual: number;
  fixedCostHorizon: number;
  netHorizon: number;
  recoveryPct: number | null;
}

export interface CarrierEconomicsEntry {
  carrier: string;
  color: string;
  energyMwh: number;
  capacityMw: number;
  revenue: number;
  variableCost: number;
  grossMargin: number;
  capturePrice: number | null;
  /** Capacity-weighted n.statistics.capacity_factor of the carrier (p.u.). */
  capacityFactor?: number | null;
  fixedCostAnnual: number;
  fixedCostHorizon: number;
  netHorizon: number;
  recoveryPct: number | null;
}

export interface GeneratorEconomics {
  currency: string;
  modeledHours: number;
  horizonYears: number;
  generators: GeneratorEconomicsEntry[];
  storage: StorageEconomicsEntry[];
  byCarrier: CarrierEconomicsEntry[];
  system: {
    revenue: number;
    variableCost: number;
    grossMargin: number;
    fixedCostAnnual: number;
    fixedCostHorizon: number;
    netHorizon: number;
    recoveryPct: number | null;
    generatorsModeled: number;
    generatorsRecovered: number;
  };
}

// ── Capacity expansion result ─────────────────────────────────────────────────

export interface ExpansionAsset {
  name: string;
  component: 'Generator' | 'StorageUnit' | 'Store' | 'Link' | 'Line';
  carrier: string;
  bus: string;
  p_nom_mw: number;
  p_nom_opt_mw: number;
  delta_mw: number;
  /** PyPSA's periodised cost per unit for the modelled horizon (`capital_cost`, or overnight x annuity x nyears). */
  capital_cost: number;
  /** n.statistics.capex over the modelled horizon (installed + expanded, no fom). */
  capex_horizon?: number;
  /** `capex_horizon / n.nyears`: the same cost per YEAR (a display basis, the only conversion made). */
  capex_annual: number;
  /** The horizon in years `capex_horizon` refers to (n.nyears). */
  nyears?: number;
  /** n.statistics.expanded_capex (new build) / installed_capex (already built, sunk) over the horizon;
   *  they sum to `capex_horizon`. Absent when the statistics could not resolve the row. */
  capex_expanded?: number;
  capex_installed?: number;
  /** n.statistics.overnight_cost (currency, not periodised). */
  overnight_total?: number;
  /** n.statistics.fom (currency per modelled horizon; pathway runs: over the periods, objective-weighted). */
  fom_total?: number;
  unit?: string;   // 'MW' (default), 'MWh' (Store), 'MVA' (Line)
  /** Pathway runs: investment periods in which the asset exists, annual CAPEX
   *  per period (keys are period years as strings) and the objective-weighted
   *  total. Absent on single-period / older runs. */
  active_periods?: number[];
  capex_by_period?: Record<string, number>;
  capex_weighted?: number;
}

// ── Plugin analytics ─────────────────────────────────────────────────────────

export type PluginFieldFormat = 'number' | 'currency' | 'table' | 'text' | 'chart';

export interface PluginFieldHint {
  label?: string;
  unit?: string;
  format?: PluginFieldFormat;
  section?: string;
}

/** One series in a line/area/bar plugin chart. */
export interface PluginChartSeries {
  /** Property name read from each row in `PluginChartSpec.rows`. */
  key: string;
  /** Legend label. Defaults to `key`. */
  label?: string;
  /** Stroke/fill colour. Defaults to a stable palette colour. */
  color?: string;
}

/** One slice of a donut plugin chart. */
export interface PluginChartSlice {
  label: string;
  value: number;
  /** Slice colour. Defaults to a stable palette colour. */
  color?: string;
}

/** A node on a `kind: 'map'` plugin chart (e.g. a region centroid). */
export interface PluginMapNode {
  /** Unique id; `PluginMapEdge.from`/`to` reference it. */
  id: string;
  label?: string;
  /** WGS84 latitude / longitude. */
  lat: number;
  lon: number;
  /** Optional magnitude (e.g. total generation) used to size the marker. */
  value?: number;
  color?: string;
  /**
   * Optional breakdown rendered as a pie at the node (e.g. generation mix by
   * carrier). When present the marker is a pie sized by `value`; otherwise a
   * plain circle.
   */
  mix?: PluginChartSlice[];
}

/** A directed edge on a `kind: 'map'` plugin chart (e.g. inter-region flow). */
export interface PluginMapEdge {
  /** Source / target node id (must match a `PluginMapNode.id`). */
  from: string;
  to: string;
  /** Optional magnitude used to weight the line. */
  value?: number;
  label?: string;
  color?: string;
}

/**
 * Data spec a plugin returns (as a `data` value whose `ui` hint has
 * `format: 'chart'`) for the host to render with the app's own chart
 * components. Plugins emit data, never markup — the host owns rendering.
 */
export interface PluginChartSpec {
  /** 'line' | 'area' | 'bar' | 'donut' | 'map'. */
  kind: ChartSectionType | 'map';
  /** Caption shown above the chart. */
  description?: string;
  /** line/area/bar: rows keyed by series `key`, plus `label`/`x` (category) or `timestamp`. */
  rows?: Array<Record<string, string | number>>;
  /** line/area/bar: series definitions. */
  series?: PluginChartSeries[];
  /** line/area/bar: stack series instead of overlaying. */
  stacked?: boolean;
  xAxisTitle?: string;
  yAxisTitle?: string;
  /** Value unit (e.g. 'MW'). Donut centre/tooltip label; y-axis title fallback. */
  unit?: string;
  showLegend?: boolean;
  /** donut: slice definitions. */
  slices?: PluginChartSlice[];
  /** map: node (e.g. region centroid) definitions. */
  nodes?: PluginMapNode[];
  /** map: directed edge (e.g. inter-region flow) definitions. */
  edges?: PluginMapEdge[];
}

export type PluginPanelLayout = 'single' | '2x1' | '1x2' | '2x2';

export interface ModulePanelTextSection {
  title?: string;
  body: string;
}

export interface ModulePanelConfig {
  descriptionLayout?: PluginPanelLayout;
  inputLayout?: PluginPanelLayout;
  outputLayout?: PluginPanelLayout;
  descriptionSections?: ModulePanelTextSection[];
}

export interface PluginAnalyticsEntry {
  name: string;
  ui: Record<string, PluginFieldHint>;
  data: Record<string, unknown>;
}

/**
 * Manifest-level declaration of a plugin's own (local) build server. Used only
 * to advise the user how to register the server in their local env file +
 * `run.command` — Ragnarok never launches it. A browser cannot discover the
 * absolute install path, so the advisory pairs these with a path placeholder.
 */
export interface PluginServerConfig {
  /** Shell command that starts the server (may activate the plugin's own venv). */
  run: string;
  /** Working directory for the command, relative to the plugin's server directory. */
  cwd?: string;
  /** Port the server listens on. */
  port?: number;
  /** Health-check path (default `/health`). */
  health?: string;
}

export interface AppliedConstraint {
  name: string;
  source: 'custom' | 'dsl' | 'plugin' | 'carrier_output_cap' | 'carrier_output_floor';
  shadowPrice?: number;
  bindingHours?: number;
}

export type ConstraintTermKind = 'gen' | 'cap' | 'cf' | 'emissions' | 'load_shed' | 'of' | 'const';

export interface ConstraintTerm {
  coef: number;
  kind: ConstraintTermKind;
  /** Legacy single-carrier selector, e.g. gen(solar). */
  carrier?: string;
  /** Column selector: generators whose `column` value is in `values`.
   * Omitted column with `values` set means the carrier column. */
  column?: string;
  values?: string[];
}

/** Structured constraint spec — the wire format the frontend sends to the backend. */
export interface ConstraintSpec {
  id?: string;
  lhs: ConstraintTerm[];
  sense: '<=' | '>=' | '==';
  rhs: ConstraintTerm[];
}

export interface RunResults {
  pluginAnalytics?: Record<string, PluginAnalyticsEntry>;
  /** Annual budgets the run applied (null / absent when it had none). */
  annualBudgets?: AnnualBudgetEntry[] | null;
  /** The fuel-costs module's per-unit breakdown (fuel / VOM / carbon per MWh_el) and ex-post LCOE (null / absent without inputs). */
  fuelCosts?: FuelCostsResult | null;
  summary: SummaryItem[];
  dispatchSeries: SeriesPoint[];
  /** Per-carrier curtailed power (MW) per snapshot — renewables (time-varying
   *  p_max_pu) only; thermal part-load is not curtailment. Backend aggregate,
   *  kept in the light analytics bundle (like dispatchSeries). */
  curtailmentSeries?: SeriesPoint[];
  /** Per-carrier storage state of charge (MWh) per snapshot. Backend
   *  aggregate, kept in the light analytics bundle. */
  storageSocSeries?: SeriesPoint[];
  generatorDispatchSeries: SeriesPoint[];
  /** Dispatched energy (MWh) of each unit in the dispatch by carrier, with load shedding, demand reductions and
   *  conversion links: the "Dispatch by unit" donut. Both add up to the same total. The per-snapshot series is
   *  fetched windowed. */
  dispatchByUnit?: Array<{ name: string; value: number; carrier?: string; color?: string; period?: number | null }>;
  /** Dispatched energy (MWh) of each generator that supplies: no load shedding or demand reduction. */
  generatorEnergy?: Array<{ name: string; value: number; carrier?: string; color?: string; curtailmentMwh?: number | null; period?: number | null }>;
  systemPriceSeries: ValuePoint[];
  systemEmissionsSeries: ValuePoint[];
  storageSeries: StoragePoint[];
  nodalPriceSeries?: SeriesPoint[];   // per-bus LMP time series
  carrierMix: MixItem[];
  costBreakdown: Array<{ label: string; value: number }>;
  nodalBalance: Array<{ label: string; load: number; generation: number }>;
  lineLoading: Array<{ label: string; value: number }>;
  expansionResults?: ExpansionAsset[];
  meritOrder?: MeritOrderEntry[];
  co2Shadow?: Co2Shadow;
  /** Per-asset competitive-benchmark economics (F0). Server-provided; see
   *  the GeneratorEconomics doc comment. */
  generatorEconomics?: GeneratorEconomics;
  /** Present only when the run was a power-flow study (pf/lpf), not an LP. */
  powerFlow?: PowerFlowResult;
  /** Present only when the run was a market-simulation study (B2). */
  marketSimulation?: MarketSimulationResult;
  /** Strategic price-maker best response (B4) — only on market-sim studies
   *  with the strategic analysis enabled. */
  strategicBidding?: StrategicBiddingResult | null;
  /** Present only when the run was an N-1 contingency analysis. */
  contingency?: ContingencyResult;
  /** Present only when the run co-optimized operating reserve. */
  reserve?: ReserveResult;
  /** Present only when the run solved each window day-ahead and in real time. */
  dayAhead?: DayAheadResult;
  /** Present only when units could retire. */
  retirement?: RetirementResult;
  /** Present only when the run had a capacity market. */
  capacityMarket?: CapacityMarketResult;
  /** Present only when the run was a thermal forced-outage Monte-Carlo reliability study. */
  outageMc?: OutageMcResult;
  /** Present only when the run was a correlated multi-driver Monte-Carlo reliability study. */
  correlatedSampling?: CorrelatedSamplingResult;
  /** Present only when the run enforced timestep-weighted ramp-rate limits. */
  ramp?: RampResult;
  /** Present only when the run was an ELCC / capacity-credit study. */
  elcc?: ElccResult;
  /** Present only when the run was a convergence-controlled sampling study. */
  convergenceSampling?: ConvergenceResult;
  /** Present only when LMP decomposition (energy vs congestion) was enabled. */
  lmpDecomposition?: LmpDecompositionResult | null;
  /** PyPSA statistics() table (per-carrier capacity/CF/curtailment/revenue/…). */
  statistics?: StatisticsResult;
  /** MGA near-optimal capacity corridor (present only when MGA was enabled). */
  nearOptimal?: NearOptimalResult;
  /** Merchant / price-taker owner economics (present only when enabled). */
  merchant?: MerchantResult;
  /** Per-company KPIs (present only when assets carry an owner tag). */
  companies?: CompanyBreakdownResult;
  /** Per-company project finance (NPV/IRR/payback/DSCR); needs an LP run. */
  companyFinance?: CompanyFinanceResult;
  companyStatement?: CompanyStatementResult;
  adequacy?: AdequacyResult | null;
  /** Unrecognised sheets from an imported workbook, kept verbatim (H2′). */
  rawSheets?: Record<string, Record<string, unknown>[]>;
  /** Price-formation view (price vs residual demand, marginal carrier). */
  priceFormation?: PriceFormationResult;
  /** Unit-commitment view (starts, start-up costs, on/off patterns). */
  commitment?: CommitmentResult;
  /** Piecewise-linear cost / efficiency curves and their solved *_piecewise_opt (P30). */
  piecewise?: PiecewiseResult | null;
  /** Scheduled maintenance of maintainable units (P11); null when none. */
  maintenance?: MaintenanceResult | null;
  /** Optimised phase-shifting transformer angles (P12); null when none. */
  phaseShifters?: PhaseShiftersResult | null;
  /** Bid-strategy simulation (markup vs price-taker baseline). */
  bidStrategy?: BidStrategyResult;
  /** Optimal-bid finder (profit-maximising markup + sweep curve). */
  optimalBid?: OptimalBidResult;
  /** Asset-swap / repowering what-if (before vs after a carrier swap). */
  assetSwap?: AssetSwapResult;
  /** ESS business case (battery size sweep vs arbitrage). */
  essBusinessCase?: EssBusinessCaseResult;
  /** PPA contract valuation (settlement vs spot). */
  ppa?: PpaResult;
  ppaExplorer?: PpaExplorerResult;
  appliedConstraints?: AppliedConstraint[];
  emissionsBreakdown?: EmissionsBreakdown;
  /** Null without pollutant rules in the model. */
  pollutants?: PollutantResults | null;
  /** The plan and the bill of a run that solved a site. */
  procurement?: ProcurementPlanResult | null;
  /** Null without fuel contracts in the model. */
  fuelContracts?: FuelContractResults | null;
  energyBalance?: EnergyBalanceResult;
  demandResponse?: DemandResponseResult;
  priceElastic?: PriceElasticResult;
  flexDemand?: FlexDemandResult | null;
  evFleets?: EvFleetsResult | null;
  narrative: string[];
  /** Unit + one-line definition of every field whose meaning follows PyPSA, keyed by field path. */
  metricDefinitions?: Record<string, MetricDefinition>;
  runMeta: {
    /** n.statistics.prices(weighting="load"): load-weighted run-average system price. Absent on older runs. */
    averageSystemPrice?: number;
    /** Sum of the cost breakdown terms before each was rounded to a whole currency unit. Absent on older runs. */
    totalCost?: number;
    snapshotCount: number;
    snapshotWeight: number;
    /** Sum of PyPSA's snapshot weightings (h) of the run. */
    modeledHours: number;
    /** PyPSA's `snapshot_weightings["generators"]` per snapshot (h), in snapshot order. A window sum multiplies each
     *  snapshot by ITS weight (a sampled run's snapshots stand for different numbers of hours). Null when the run
     *  stores no outputs to rebuild a network from; absent on a payload older than the field. */
    snapshotWeights?: number[] | null;
    storeWeight: number;
    planningMode?: PlanningMode;
    investmentPeriods?: number[];
    /** Year -> price schedule the run solved with (fallback source for the frozen schedule). */
    carbonPriceSchedule?: CarbonPriceScheduleEntry[] | null;
    rolling?: {
      enabled: boolean;
      horizonSnapshots: number;
      overlapSnapshots: number;
      stepSnapshots: number;
      windowCount: number;
    };
    /** Sampled-blocks test run: snapshotWeight carries the full-window
     *  scaling (W/M); null/absent for contiguous runs. For mode 'average',
     *  blockCount is the number of periods folded into the profile. */
    sampling?: {
      enabled: boolean;
      mode: 'count' | 'gap' | 'average';
      blockSize: number;
      blockCount: number;
      gapSnapshots: number;
      sampledSnapshots: number;
      representedSnapshots: number;
      scale: number;
    } | null;
  };
  pathway?: {
    enabled: boolean;
    periods: number[];
    selectedPeriod: number | null;
    snapshotMappingMode: SnapshotMappingMode;
    summaries: PathwayPeriodSummary[];
  };
  rolling?: {
    enabled: boolean;
    horizonSnapshots: number;
    overlapSnapshots: number;
    stepSnapshots: number;
    windowCount: number;
    windows: RollingWindowSummary[];
  };
  stochastic?: StochasticResult | null;
  securityConstrained?: { enabled: boolean; branchCount: number } | null;
  assetDetails: {
    generators: Record<string, GeneratorDetail>;
    buses: Record<string, BusDetail>;
    storageUnits: Record<string, StorageUnitDetail>;
    stores: Record<string, StoreDetail>;
    branches: Record<string, BranchDetail>;
    processes: Record<string, ProcessDetail>;
    shuntImpedances: Record<string, ShuntImpedanceDetail>;
  };
  /**
   * Full PyPSA-native output dataset built directly from the solved network.
   * Used by Export Project (and round-tripped by Import Project) so the
   * full input + output workbook can be assembled entirely on the frontend
   * — the backend keeps no xlsx artifact.
   *
   * - `static[list_name][component_name][attr]` — solved scalar output
   *   attributes (e.g. `p_nom_opt`, `mu_*`).
   * - `series[<list_name>-<attr>]` — solved time-series sheets keyed by
   *   PyPSA's native `<list>-<attr>` convention (e.g. `generators-p`,
   *   `buses-marginal_price`). Each row has a `name` column (ISO
   *   timestamp) and one numeric column per component.
   */
  outputs?: {
    static: Record<string, Record<string, Record<string, Primitive>>>;
    series: Record<string, GridRow[]>;
    /** Light analytics view only: the names of the output series sheets that
     *  were stripped (`series` is null there). Lets a viewer detect it must
     *  refetch the full bundle to client-derive analytics. Absent on a full
     *  bundle, where `series` itself is populated. */
    seriesSheets?: string[];
    /** Carrier and buses of the components that the run added itself, by list name: the model has no rows for them. */
    added?: Record<string, Record<string, Record<string, Primitive>>>;
  };
}

// ── Run history ───────────────────────────────────────────────────────────────

export interface RunHistoryEntry {
  id: string;
  label: string;
  scenarioLabel?: string | null;
  savedAt: string;
  filename: string;
  carbonPrice: number;
  /**
   * Discount rate this run was derived with. Optional for backward
   * compatibility: entries persisted before it was captured fall back to the
   * current setting when re-deriving pathway KPIs.
   */
  discountRate?: number;
  snapshotStart: number;
  snapshotEnd: number;
  snapshotWeight: number;
  activeConstraints: CustomConstraint[];
  /**
   * Row count per workbook sheet at the time of this run. Keyed by the
   * canonical sheet name from the PyPSA schema (e.g. `generators`, `buses`,
   * `storage_units`). New PyPSA components flow in automatically when the
   * schema is regenerated — no UI changes required.
   */
  componentCounts: Record<string, number>;
  pinned: boolean;
  inComparison: boolean;   // false = excluded from Comparison tab, still in history
  results: RunResults;
  /**
   * Full workbook topology submitted for this run. Analytics (map geometry,
   * per-asset derivation) bind to this snapshot so a restored run shows its
   * own buses/lines/generators rather than the live model the user may have
   * edited since. Optional for backward compatibility: entries persisted
   * before per-run snapshots were captured fall back to the live model.
   */
  model?: WorkbookModel;
}

/**
 * Lightweight metadata for a run persisted server-side. Every successful solve
 * is stored automatically (the backend is the single source of truth for run
 * history). Mirrors the meta sidecar written by `backend/app/run_store.py`
 * (`<name>.meta.json`). The heavy bundle (full model + results) is fetched on
 * demand via `GET /api/runs/{name}`.
 *
 * The light fields (`summary`, `carrierMix`, `pathway`, `rolling`,
 * `scenarioLabel`) carry exactly what Analytics → Comparison needs, so the
 * Comparison tab renders straight from `GET /api/runs` without a heavy fetch.
 */
export interface BackendRunMeta {
  /** The point of the log that each part was at when the run was submitted (File > Log). Absent where nothing was applied, and on older runs. */
  logPoints?: Record<string, { label: string; point: number; branch: string; text: string; time: string }>;
  name: string;
  savedAt: string;
  /** When the solve started / finished (ISO UTC), and its wall-clock seconds.
   *  Null on imports and on runs stored before timing was recorded. */
  startedAt?: string | null;
  finishedAt?: string | null;
  durationSeconds?: number | null;
  label: string;
  filename: string;
  snapshotStart: number | null;
  snapshotEnd: number | null;
  snapshotWeight: number | null;
  componentCounts: Record<string, number>;
  /** First ~4 entries of the run summary (label/value KPI cards). */
  kpis: Array<{ label: string; value: string | number }>;
  sizeBytes: number;
  /** Full run summary (KPI rows). Powers the Comparison table's Results section. */
  summary?: SummaryItem[];
  /** Carrier generation mix (label/value/color). Powers Comparison dispatch totals. */
  carrierMix?: MixItem[];
  /** Light pathway projection (no time-series) for Comparison. */
  pathway?: {
    enabled?: boolean;
    periods?: number[];
    selectedPeriod?: number | null;
    summaries?: PathwayPeriodSummary[];
  } | null;
  /** Light rolling-horizon projection (no time-series) for Comparison. */
  rolling?: {
    enabled?: boolean;
    horizonSnapshots?: number;
    overlapSnapshots?: number;
    windowCount?: number;
  } | null;
  /** Scenario label this run was solved under, for cross-scenario pivots. */
  scenarioLabel?: string | null;
  /** True once the server has finished pre-building the run's xlsx, so the
   *  export package can be downloaded. Until then the UI shows "Preparing…". */
  xlsxReady?: boolean;
  // ── History-card display fields ──
  /** Calendar year of the run's first snapshot. */
  scenarioYear?: number | null;
  /** Effective resolution = hours per snapshot (snapshotWeight). */
  resolutionHours?: number | null;
  /** Rolling-horizon batch (window) count, if rolling was used. */
  windowCount?: number | null;
  /** Total annual energy demand (MWh) — sum of the load profile. */
  totalDemandMwh?: number | null;
  /** Short chips for non-standard / notable settings (carbon price, force-LP,
   *  load-shed, custom solver, pathway, stochastic, N-1, constraint count). */
  tags?: string[];
  /** Set on the LT, MT and ST runs of one Run chain. `period`: investment period in a pathway. */
  chain?: { id: string; stage: 'lt' | 'mt' | 'st'; period?: number | null } | null;
  /** How this entry entered History: a normal solve (`'solve'`) or imported
   *  results (`'xlsx_import'` for a project / workbook file, `'netcdf_import'` for a
   *  solved PyPSA network). Absent on legacy entries → treat
   *  as `'solve'`. Drives the History "imported" chip. */
  origin?: string;
}

/** A run on the backend's serial queue (GET /api/queue). */
export interface QueueJob {
  id: string;
  label: string;
  status: 'queued' | 'staged' | 'running' | 'done' | 'error' | 'cancelled';
  submittedAt: string;
  startedAt?: string | null;
  finishedAt?: string | null;
  error?: string | null;
  payloadAvailable?: boolean;
  /** Cores assigned to this solve — actual once running, projected while queued. */
  cores?: number | null;
  // Display-only run settings.
  snapshots?: number | null;
  snapshotWeight?: number | null;
  scenarioLabel?: string | null;
  solver?: string | null;
  solverThreads?: number | null;
  carbonPrice?: number | null;
  rolling?: boolean;
  pathway?: boolean;
  /** MT and ST in one run (Chain tab). */
  chain?: boolean;
  /** History name of the run a finished job stored. */
  runName?: string | null;
  backend?: string | null;
  filename?: string | null;
  /** Live progress while running; null when the job reports none. */
  progress?: RunProgress | null;
  /** How long comparable stored runs took; null when there are none. */
  estimate?: RunEstimate | null;
}

/** Where a running solve is (backend/run/queue/progress/solve_progress.py). */
export interface RunProgress {
  phase: 'building' | 'solving' | 'crossover' | 'results';
  /** The stage of a chain run; the rest counts within it. */
  part?: string;
  /** Investment periods of a chain solved side by side; `fraction` is then the share of them that is finished. */
  parts?: { name: string; status: 'waiting' | 'running' | 'done' | 'error'; progress?: RunProgress | null }[];
  /** What HiGHS is doing; null when its log does not say. */
  method?: 'presolve' | 'ipm' | 'simplex' | 'mip' | null;
  iteration?: number;
  /** Largest relative error of the last interior-point iteration. */
  error?: number;
  /** MILP optimality gap as a fraction; null until an integer solution is found. */
  gap?: number | null;
  /** 0..1, only for interior point (accuracy reached) and rolling horizon (windows solved). */
  fraction?: number;
  /** Problem number within the run, and how many there are when known (rolling windows). */
  solveIndex?: number | null;
  solveCount?: number | null;
  /** Rolling horizon only, from the windows already solved. */
  remainingSeconds?: number | null;
}

/** Duration of the stored runs most like a queued one (backend/run/queue/progress/estimate.py). */
export interface RunEstimate {
  /** Median. */
  seconds: number;
  lowSeconds: number;
  highSeconds: number;
  runs: number;
}

/** Response of GET /api/queue: the jobs plus the server's concurrency budget. */
export interface QueueResponse {
  jobs: QueueJob[];
  concurrency: number;
  maxConcurrency: number;
  cpuCount: number;
}

export type AnalyticsFocus =
  | { type: 'system' }
  | { type: 'generator'; key: string }
  | { type: 'bus'; key: string }
  | { type: 'storageUnit'; key: string }
  | { type: 'store'; key: string }
  | { type: 'branch'; key: string }
  | { type: 'process'; key: string }
  | { type: 'shuntImpedance'; key: string };

// ── Analytics / chart types ───────────────────────────────────────────────────

export interface TimeSeriesSeries {
  key: string;
  label: string;
  color: string;
}

export interface TimeSeriesRow {
  label: string;
  timestamp?: string;
  [key: string]: string | number | undefined;
}

export interface MetricOption {
  key: string;
  label: string;
  unit: string;
  rows: TimeSeriesRow[];
  series: TimeSeriesSeries[];
  reducer: 'sum' | 'mean' | 'last';
  allowDonut: boolean;
}

export type GroupByOption = 'carrier' | 'asset';

export interface ChartSectionConfig {
  id: number;
  focusType: AnalyticsFocus['type'];  // per-card component selection
  focusKeys: string[];                // [] = all assets of that type; ['x'] = single
  groupBy: GroupByOption;             // how multi-asset series are combined
  busFilter: string[];                // secondary filter: keep only assets on these buses ([] = all)
  carrierFilter: string[];            // secondary filter: keep only generators with these carriers ([] = all)
  metricKey: string;
  chartType: ChartSectionType;
  timeframe: TimeframeOption;
  startIndex: number;
  endIndex: number;
  stacked: boolean;
  /** Dispatch / output charts: stack curtailed MW on top in a lighter shade (default off). */
  showCurtailment?: boolean;
  // ── Appearance (all optional; undefined = sensible default) ──
  xAxisTitle?: string;       // custom x-axis caption ('' / undefined = none)
  yAxisTitle?: string;       // custom y-axis caption ('' / undefined = none)
  showLegend?: boolean;      // default true
  showAxisLabels?: boolean;  // default true — tick labels on both axes
  xLabelAngle?: number;      // rotation (deg) of x-axis tick labels; 0 = horizontal
  // The per-asset temporal window is the slider range itself: `endIndex` (full-
  // run index) is how much stripped per-component series gets hydrated. A
  // preset's "unbounded" endIndex resolves to a 1-week default for per-asset
  // charts (DEFAULT_CHART_WINDOW_HOURS); see effectiveEndIndex in results/results/history/api.
}

// ── Tables pane ───────────────────────────────────────────────────────────────

export type TableSelKind = 'static' | 'ts';
export interface TableSel { kind: TableSelKind; sheet: AnySheetName }

// ── Module host types ────────────────────────────────────────────────────────

export interface ModuleHostRoot {
  label: string;
  path: string;
  configuredPath: string;
  exists: boolean;
  isDirectory: boolean;
  managed: boolean;
}

export type ModuleConfigFieldType = 'number' | 'boolean' | 'string' | 'select' | 'multi-select' | 'carrier-select' | 'file' | 'table' | 'action' | 'group';

/**
 * Dynamic option source for a `select` / `multi-select` field or a `select`
 * table column. Resolved at render time to a list of `{ value, label }`.
 * When present it takes precedence over a static `options` array; if it
 * resolves to nothing (e.g. no model loaded yet) the static `options` are
 * used as a fallback.
 */
export interface ModuleConfigOptionsFrom {
  /**
   * - `'model'`  — distinct values from a workbook sheet (e.g. bus names).
   * - `'config'` — distinct values from a sibling `table` field's current rows
   *   (e.g. a `province_mapping` table the user is editing).
   * - `'server'` — rows fetched from the plugin's own HTTP server (POST
   *   `endpoint` with `{config}`, response `{rows: [...]}`), e.g. the full
   *   imported generator fleet. Filtered/labelled client-side like the others.
   *   Used by FRONTEND plugins (which run their own server).
   * - `'plugin'` — rows fetched from a BACKEND plugin's `options(name, …)` hook
   *   via Ragnarok (`POST /api/plugins/{id}/options`, response `{rows: [...]}`).
   *   No external server; the backend plugin owns the logic. Filtered/labelled
   *   client-side like the others.
   */
  source: 'model' | 'config' | 'server' | 'plugin';
  /** For `source: 'model'`: the workbook sheet name (e.g. `'buses'`). */
  sheet?: string;
  /** For `source: 'config'`: the sibling config field key whose rows to read. */
  field?: string;
  /** For `source: 'server'`: the POST path (e.g. `'/generators'`). */
  endpoint?: string;
  /**
   * For `source: 'plugin'`: the option-set id passed to the plugin's
   * `options(name, …)` hook (e.g. `'/demand_values'`).
   */
  name?: string;
  /**
   * For `source: 'server'`: config field holding the server base URL
   * (defaults to `http://127.0.0.1:8765`).
   */
  baseUrlField?: string;
  /** Row property used as the option value. Defaults to `'name'`. */
  column?: string;
  /** Row property used as the option label. Defaults to `column`. */
  labelColumn?: string;
  /**
   * Append `" (row[labelSuffixColumn])"` to each option label — e.g. show a
   * generator's `build_year` next to its name.
   */
  labelSuffixColumn?: string;
  /**
   * Keep only rows that satisfy the condition(s). One condition or an array
   * (all must pass / AND). Each compares `column` to a threshold (`value`
   * literal, or `valueFrom` a sibling config field). Numeric ops
   * (`>=` `<=` `>` `<`) coerce both sides to numbers; equality (`==` `!=`)
   * compares numerically when the threshold is a number, else as strings
   * (e.g. carrier). A blank threshold makes that condition a no-op.
   */
  filter?: ModuleConfigOptionsFilter | ModuleConfigOptionsFilter[];
}

/** One condition for `ModuleConfigOptionsFrom.filter`. */
export interface ModuleConfigOptionsFilter {
  column: string;
  /**
   * Numeric (`>=` `<=` `>` `<`) or equality (`==` `!=`, numeric or string), or
   * set membership (`in` / `not-in`) when the threshold is an array (e.g. a
   * multi-select field value). An empty/blank threshold is a no-op.
   */
  op?: '>=' | '<=' | '>' | '<' | '==' | '!=' | 'in' | 'not-in';
  value?: string | number;
  valueFrom?: string;
}

/** Column descriptor for an editable 'table' config field. */
export interface ModuleConfigTableColumn {
  /** Property name on each row object. Required. */
  key: string;
  /** Header label. Defaults to `key`. */
  label?: string;
  /** Cell input type. Defaults to 'string'. `'display'` is a read-only text
   * cell whose value is looked up per row via `lookup` (not editable, not
   * stored on the row). */
  type?: 'string' | 'number' | 'select' | 'display';
  /** Options for 'select'-typed cells. */
  options?: Array<{ value: string; label?: string }>;
  /** Dynamic option source for 'select'-typed cells. Overrides `options`. */
  optionsFrom?: ModuleConfigOptionsFrom;
  /**
   * Per-row dependent options for 'select'-typed cells: the option source is
   * chosen by the value of another column in the SAME row. Read
   * `row[switchColumn]`, look it up in `cases`, and resolve that
   * `ModuleConfigOptionsFrom` (config/model/server) for this row. Falls back to
   * `options` when the switch value is blank or has no matching case. Overrides
   * `optionsFrom`. Lets e.g. a "value" column show bus names when its row's
   * "resolution" is `bus` and region labels when it is `group2`.
   */
  optionsFromByColumn?: {
    switchColumn: string;
    cases: Record<string, ModuleConfigOptionsFrom>;
  };
  /**
   * For `'display'` cells: look up the text from a server dataset keyed by
   * another column in the same row. The host POSTs `{config}` to `endpoint`,
   * expects `{rows:[...]}`, then shows the `valueColumn` of the row whose
   * `keyColumn` equals this row's `matchColumn` value.
   */
  lookup?: {
    source: 'server' | 'plugin';
    /** For `source: 'server'`: the POST path. */
    endpoint?: string;
    /** For `source: 'plugin'`: the backend-plugin `options(name, …)` id. */
    name?: string;
    baseUrlField?: string;
    /** This row's column to match on (e.g. `'generator'`). */
    matchColumn: string;
    /** Fetched-row column matched against `matchColumn` (defaults to it). */
    keyColumn?: string;
    /** Fetched-row column whose value is displayed. */
    valueColumn: string;
  };
  /** Optional CSS width (px or rem string, or number-as-px). */
  width?: string | number;
}

/** Condition under which a config field is visible. */
export interface ModuleConfigVisibleWhen {
  /** Sibling field key whose current value drives visibility. */
  field?: string;
  /** Field is visible iff sibling value strictly equals this. */
  equals?: string | number | boolean;
  /** OR-composition: visible when ANY sub-gate matches. Takes precedence over field/equals. */
  anyOf?: Array<{ field: string; equals: string | number | boolean }>;
}

export interface ModuleConfigField {
  type: ModuleConfigFieldType;
  label?: string;
  description?: string;
  default?: unknown;
  unit?: string;
  min?: number;
  max?: number;
  step?: number;
  options?: Array<{ value: unknown; label: string }>;
  /** For 'select' / 'multi-select' fields: dynamic option source. Overrides `options`. */
  optionsFrom?: ModuleConfigOptionsFrom;
  /**
   * For 'select' fields: prepend an empty `''` option so the user can clear the
   * selection back to unset. Label defaults to "— none —" (override with
   * `emptyLabel`). Use for optional selects whose blank value is meaningful.
   */
  clearable?: boolean;
  emptyLabel?: string;
  /** For 'file' fields: MIME types / extension filter passed to <input accept>. */
  accept?: string;
  /**
   * For 'file' fields: when true, the picker reads the file as a base64 data
   * URL (readAsDataURL) instead of text (readAsText). Use for binary formats
   * like xlsx, png, parquet where UTF-8 decoding would corrupt the bytes.
   * The plugin receives `content` as `data:<mime>;base64,<payload>`.
   */
  binary?: boolean;
  /** For 'table' fields: column schema. Required when type === 'table'. */
  columns?: ModuleConfigTableColumn[];
  /** For 'table' fields: max visible height in px before the body scrolls. Defaults to 260. */
  maxHeight?: number;
  /**
   * For 'group' fields in a two-column input layout: which column this group's
   * box belongs to. When any group declares a column, the host renders the
   * input as two stacked columns (with a draggable divider) instead of a grid,
   * so e.g. control boxes stay left and reference tables stay right.
   */
  column?: 'left' | 'right';
  /** Field is hidden unless this gate is satisfied. */
  visibleWhen?: ModuleConfigVisibleWhen;
  /**
   * For 'action' fields: the name of the plugin hook to invoke when the
   * button is clicked. `"transform"` runs the plugin's transform/contribute
   * and merges the result into the workbook (no solve). Any other name (e.g.
   * `"connect"`) invokes the same-named exported function on the plugin
   * module; its returned `{ ok, message }` drives a success/error toast.
   */
  hook?: string;
  /** For 'action' fields: button style. Defaults to 'primary'. */
  variant?: 'primary' | 'secondary';
  /** For 'action' fields: toast text on success. */
  successMessage?: string;
}

export interface PluginFileValue {
  name: string;
  content: string;
  mime: string;
}

export type ModuleConfigSchema = Record<string, ModuleConfigField>;

export interface ModuleDescriptor {
  id: string;
  name: string;
  version: string;
  sdkVersion: string;
  entry: string;
  entryPath: string;
  entryExists: boolean;
  description: string;
  capabilities: ModuleCapability[];
  permissions: ModulePermission[];
  compatible: boolean;
  valid: boolean;
  status: 'ready' | 'invalid' | 'incompatible';
  diagnostics: string[];
  manifestPath: string;
  modulePath: string;
  isManaged: boolean;
  config?: ModuleConfigSchema;
  panel?: ModulePanelConfig;
}

export interface ModuleHostInventory {
  host: {
    sdkVersion: string;
    supportedCapabilities: ModuleCapability[];
    supportedPermissions: ModulePermission[];
    managedRoot: ModuleHostRoot;
  };
  modules: ModuleDescriptor[];
  summary: {
    discovered: number;
    ready: number;
    invalid: number;
    incompatible: number;
  };
}

// ── Fuel costs ────────────────────────────────────────────────────────────────

export interface FuelCostParts { fuel: number | null; vom: number | null; carbon: number | null; other: number | null; total: number | null }

/** One Generator / Link of the module's plan (`POST /api/fuel-costs/preview`, and `result.fuelCosts.units`). */
export interface FuelCostUnit {
  component: 'Generator' | 'Link';
  name: string;
  carrier: string;
  /** generator | supplier | link-supplied | link-direct | vom-only */
  role: string;
  fuelCarrier: string | null;
  suppliers: string[];
  /** applied | unpriced | skipped */
  status: string;
  reason: string;
  efficiencyMean: number | null;
  vom: number | null;
  vomSource: string;
  snapshots: number;
  pricedSnapshots: number;
  unpricedSnapshots: number;
  marginalCost: { oldMean: number | null; newMean: number | null; newMin: number | null; newMax: number | null; basis: string };
  /** MWh_el, or MWh_th for a fuel supplier. */
  basis: string;
  timeMean: FuelCostParts;
  dispatchWeighted?: FuelCostParts;
  generationMwh?: number | null;
  lcoe?: (FuelCostParts & { value: number | null; capex: number | null; fom: number | null }) | null;
}

/** One scenario of a stochastic preview: its own units (fuel price, efficiency and overrides of that scenario). */
export interface FuelCostScenario { name: string; weight: number; units: FuelCostUnit[]; notes?: string[] }

export interface FuelCostsPreview {
  active: boolean;
  carbonPriceActive: boolean;
  units: FuelCostUnit[];
  priceSources: Record<string, string>;
  notes: string[];
  basis: string;
  inputs?: { priceSheet: string; vomSheet: string; flatColumn: string };
  smp: { source: string; note: string };
  /** Present when the request carried an enabled stochastic config. */
  scenarios?: FuelCostScenario[] | null;
}

/** `result.fuelCosts` of a run: the preview rows plus dispatch-weighted components, generation and LCOE. */
export interface FuelCostsResult extends Omit<FuelCostsPreview, 'active' | 'basis' | 'inputs' | 'scenarios'> {
  enabled: boolean;
  /** Stochastic run: `units` are this scenario's; `scenarios` / `expected` carry every scenario and the probability-weighted mean. */
  representativeScenario?: string;
  scenarios?: FuelCostScenario[];
  expected?: { units: FuelCostUnit[]; basis: string };
  currency: string;
  weighting: string;
}
