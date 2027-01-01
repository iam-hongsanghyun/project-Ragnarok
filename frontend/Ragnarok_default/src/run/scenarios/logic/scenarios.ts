import {
  CapacityMarketConfig,
  ProcurementConfig,
  DayAheadConfig,
  RetirementConfig,
  CarbonPriceScheduleEntry,
  ContingencyConfig,
  AssetSwapConfig,
  BidStrategyConfig,
  ConvergenceConfig,
  CorrelatedSamplingConfig,
  CustomConstraint,
  ElccConfig,
  EssConfig,
  PpaConfig,
  DemandResponseConfig,
  FinanceConfig,
  GridRow,
  LmpDecompositionConfig,
  MgaConfig,
  MerchantConfig,
  ModelOverride,
  OutageMcConfig,
  PathwayConfig,
  AuctionConfig,
  MarketSimConfig,
  PowerFlowConfig,
  Primitive,
  RampConfig,
  ReserveConfig,
  RollingHorizonConfig,
  SamplingConfig,
  ScenarioCatalog,
  ScenarioPreset,
  SecurityConstrainedConfig,
  StochasticConfig,
  WorkbookModel,
} from 'app/types';
import { defaultPathwayConfig } from 'structure/horizon/logic/pathway';
import { defaultRollingConfig, normalizeRollingConfig } from 'structure/horizon/logic/rolling';
import { cloneSamplingConfig, defaultSamplingConfig } from 'structure/horizon/logic/sampling';
import { SCENARIO_SHEET } from 'app/workbook/sheetNames';
import { defaultRetirementConfig } from 'app/retirement/logic/config';

function primitiveBoolean(value: Primitive, fallback: boolean): boolean {
  if (typeof value === 'boolean') return value;
  if (typeof value === 'number') return value !== 0;
  if (typeof value === 'string') {
    const normalized = value.trim().toLowerCase();
    if (normalized === 'true' || normalized === '1' || normalized === 'yes') return true;
    if (normalized === 'false' || normalized === '0' || normalized === 'no') return false;
  }
  return fallback;
}

function primitiveNumber<F = number>(value: Primitive, fallback: F | number = 0): number | F {
  if (typeof value === 'number' && Number.isFinite(value)) return value;
  if (typeof value === 'string') {
    const parsed = Number(value);
    if (Number.isFinite(parsed)) return parsed;
  }
  return fallback;
}

function primitiveString(value: Primitive, fallback = ''): string {
  return typeof value === 'string' ? value : fallback;
}

function clonePathwayConfig(config: PathwayConfig): PathwayConfig {
  return {
    ...config,
    periods: config.periods.map((row) => ({ ...row })),
  };
}

function cloneRollingConfig(config: RollingHorizonConfig): RollingHorizonConfig {
  return normalizeRollingConfig({ ...config });
}

function cloneConstraints(constraints: CustomConstraint[]): CustomConstraint[] {
  return constraints.map((row) => ({ ...row }));
}

export function defaultStochasticConfig(): StochasticConfig {
  return { enabled: false, scenarios: [] };
}

export function defaultSclopfConfig(): SecurityConstrainedConfig {
  return { enabled: false };
}

export function defaultReserveConfig(): ReserveConfig {
  return { enabled: false, requirementType: 'fraction', fraction: null, providers: 'all', reserveCost: 0 };
}

export function defaultProcurementConfig(): ProcurementConfig {
  return { enabled: false };
}

/** The numbers are blank: a run asks for them, because none of them has a usual value. */
export function defaultCapacityMarketConfig(): CapacityMarketConfig {
  return { enabled: false, mode: 'clearing', requirement: 'peak', marginPct: null, requirementMw: null, shortfallPrice: null, payment: null, credits: [] };
}

function cloneRetirementConfig(config?: Partial<RetirementConfig>): RetirementConfig {
  return { ...defaultRetirementConfig(), ...config, rules: (config?.rules ?? []).map((r) => ({ ...r, values: [...(r.values ?? [])] })) };
}

function cloneCapacityMarketConfig(config?: Partial<CapacityMarketConfig>): CapacityMarketConfig {
  return { ...defaultCapacityMarketConfig(), ...config, credits: (config?.credits ?? []).map((r) => ({ ...r })) };
}

/** Mirrors backend/run/engine/day_ahead_config.py DEFAULTS. */
export function defaultDayAheadConfig(): DayAheadConfig {
  return {
    enabled: false,
    intervalHours: null,
    lookaheadHours: null,
    loadErrorPct: 0,
    windErrorPct: 0,
    solarErrorPct: 0,
    errorPersistence: null,
    errorCorrelation: null,
    seed: 1,
    knownHours: 0,
    slowMinUpHours: 4,
    reserveHeldPct: 0,
    storageBandPct: 25,
    outages: 'known',
    pricing: true,
  };
}

export function defaultOutageMcConfig(): OutageMcConfig {
  return {
    enabled: false,
    nMembers: 200,
    seed: 42,
    forcedOutageRate: null,
    mttrHours: null,
    includeRenewableEnsemble: false,
    physicalRiskUplift: false,
    physicalRiskSessionId: '',
  };
}

export function defaultCorrelatedSamplingConfig(): CorrelatedSamplingConfig {
  return {
    enabled: false,
    nMembers: 200,
    seed: 42,
    loadSensitivity: null,
    renewableSensitivity: null,
    inflowSensitivity: null,
    loadStd: null,
    renewableStd: null,
    inflowStd: null,
  };
}

export function defaultRampConfig(): RampConfig {
  return { enabled: false, rampLimitUp: null, rampLimitDown: null, appliesTo: 'all' };
}

export function defaultElccConfig(): ElccConfig {
  return {
    enabled: false,
    nMembers: 200,
    seed: 42,
    forcedOutageRate: null,
    mttrHours: null,
    carriers: [],
  };
}

export function defaultConvergenceConfig(): ConvergenceConfig {
  return {
    enabled: false,
    targetMetric: 'eue',
    tolerance: 0.05,
    batchSize: 50,
    maxMembers: 2000,
    seed: 42,
    forcedOutageRate: null,
    mttrHours: null,
    maintenanceEnabled: false,
    maintenanceWeeks: null,
    maintenanceCarriers: [],
  };
}

export function defaultLmpDecompositionConfig(): LmpDecompositionConfig {
  return { enabled: false, referenceMode: 'load-weighted', referenceBus: '' };
}

export function defaultPowerFlowConfig(): PowerFlowConfig {
  return { enabled: false, linear: false };
}

export function defaultAuctionConfig(): AuctionConfig {
  return defaultMarketSimConfig().auction as AuctionConfig;
}

export function defaultMarketSimConfig(): MarketSimConfig {
  return {
    enabled: false, pricing: 'uniform', voll: null, chargeQuantile: null, dischargeQuantile: null,
    clearingModel: 'singleSided', demandElasticFraction: null, demandWtp: null, demandBids: [],
    engine: 'stack', auction: {
      network: 'single', zoneColumn: 'zone', zoneLimits: 'lines', hours: 24, unitCommitment: false, ramps: false,
      storage: 'rule', blockLoss: 'mark', makeWhole: false, mipGap: 0.0001,
    },
  };
}

export function defaultContingencyConfig(): ContingencyConfig {
  return { enabled: false };
}

export function defaultMgaConfig(): MgaConfig {
  return { enabled: false, slack: null, carriers: [] };
}

export function defaultMerchantConfig(): MerchantConfig {
  return { enabled: false, owner: '', priceSource: '', flatPrice: null };
}

export function defaultBidStrategyConfig(): BidStrategyConfig {
  return { enabled: false, mode: 'fixed', owner: '', markupType: 'percent', markup: null, maxMarkup: null, steps: 8 };
}

export function defaultAssetSwapConfig(): AssetSwapConfig {
  return { enabled: false, removeFilters: [], addCarrier: '', addCapitalCost: null, addMarginalCost: null, replaceRatio: 1, sizeReplacement: false, addStorageMW: 0, addStorageHours: null, addStorageCapexPerMW: null };
}

export function defaultEssConfig(): EssConfig {
  return { enabled: false, bus: '', maxHours: null, capitalCostPerMW: null, minSizeMW: null, maxSizeMW: null, steps: 6, roundTripEfficiency: 1 };
}

export function defaultPpaConfig(): PpaConfig {
  return { enabled: false, owner: '', volumeType: 'generation', flatMW: null, strikePrice: null };
}

export function defaultDemandResponseConfig(): DemandResponseConfig {
  return { enabled: false, loads: [], shiftFraction: null, maxShiftHours: null, elasticEnabled: false, elasticFraction: null, wtpMax: null, elasticTiers: 4 };
}

export function defaultOwnerColumn(): string {
  return 'owner';
}

export function defaultFinanceConfig(): FinanceConfig {
  return { gearing: 0, interestRate: null, tenorYears: null };
}

function cloneStochasticConfig(config: StochasticConfig): StochasticConfig {
  return {
    ...config,
    scenarios: (config.scenarios ?? []).map((s) => ({
      ...s,
      overrides: (s.overrides ?? []).map((o) => ({ ...o })),
    })),
  };
}

function cloneSclopfConfig(config: SecurityConstrainedConfig): SecurityConstrainedConfig {
  return { ...config };
}

function cloneReserveConfig(config: ReserveConfig): ReserveConfig {
  return { ...cloneReserveRegions(config), ...(config.products?.length ? { products: config.products.map(cloneReserveRegions) } : {}) };
}

function cloneReserveRegions<T extends Pick<ReserveConfig, 'regions' | 'regionSharing'>>(product: T): T {
  return {
    ...product,
    ...(product.regions ? { regions: product.regions.map((r) => ({ ...r })) } : {}),
    ...(product.regionSharing ? { regionSharing: product.regionSharing.map((r) => ({ ...r })) } : {}),
  };
}

function cloneOutageMcConfig(config: OutageMcConfig): OutageMcConfig {
  return { ...config };
}

function cloneCorrelatedSamplingConfig(config: CorrelatedSamplingConfig): CorrelatedSamplingConfig {
  return { ...config };
}

function cloneRampConfig(config: RampConfig): RampConfig {
  return { ...config };
}

function cloneElccConfig(config: ElccConfig): ElccConfig {
  return { ...config, carriers: [...(config.carriers ?? [])] };
}

function cloneConvergenceConfig(config: ConvergenceConfig): ConvergenceConfig {
  return { ...config, maintenanceCarriers: [...(config.maintenanceCarriers ?? [])] };
}

function cloneLmpDecompositionConfig(config: LmpDecompositionConfig): LmpDecompositionConfig {
  return { ...config };
}

function clonePowerFlowConfig(config: PowerFlowConfig): PowerFlowConfig {
  return { ...config };
}

function cloneMarketSimConfig(config: MarketSimConfig): MarketSimConfig {
  // Merge over defaults so scenarios saved before the clearing-model fields
  // existed pick them up rather than carrying undefined.
  return { ...defaultMarketSimConfig(), ...config, auction: { ...defaultAuctionConfig(), ...config.auction } };
}

function cloneContingencyConfig(config: ContingencyConfig): ContingencyConfig {
  return { ...config };
}

function cloneMgaConfig(config: MgaConfig): MgaConfig {
  return { ...config, carriers: [...(config.carriers ?? [])] };
}

function cloneMerchantConfig(config: MerchantConfig): MerchantConfig {
  return { ...config, priceSeries: config.priceSeries ? [...config.priceSeries] : undefined };
}

function cloneBidStrategyConfig(config: BidStrategyConfig): BidStrategyConfig {
  return { ...config };
}

function cloneAssetSwapConfig(config: AssetSwapConfig): AssetSwapConfig {
  return { ...config, removeFilters: (config.removeFilters ?? []).map((f) => ({ ...f, values: [...(f.values ?? [])] })) };
}

function cloneEssConfig(config: EssConfig): EssConfig {
  return { ...config };
}

function clonePpaConfig(config: PpaConfig): PpaConfig {
  return { ...config };
}

function cloneDemandResponseConfig(config: DemandResponseConfig): DemandResponseConfig {
  return { ...config, loads: [...(config.loads ?? [])] };
}

function cloneFinanceConfig(config: FinanceConfig): FinanceConfig {
  return { ...config };
}

function cloneSchedule(schedule: CarbonPriceScheduleEntry[]): CarbonPriceScheduleEntry[] {
  return (schedule ?? []).map((row) => ({ ...row }));
}

function cloneModelOverrides(overrides: ModelOverride[] | undefined): ModelOverride[] {
  return (overrides ?? [])
    .filter((o): o is ModelOverride => !!o && !!o.sheet && !!o.name && !!o.column)
    .map((o) => ({ sheet: o.sheet, name: o.name, column: o.column, value: o.value }));
}

export function createScenarioId(): string {
  return `scenario-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
}

export function buildScenarioPreset(input: {
  id?: string;
  label?: string;
  notes?: string;
  snapshotStart: number;
  snapshotEnd: number | null;
  snapshotWeight: number;
  carbonPrice: number | null;
  carbonPriceSchedule?: CarbonPriceScheduleEntry[];
  discountRate: number | null;
  forceLp: boolean;
  enableLoadShedding: boolean | null;
  loadSheddingCost: number | null;
  pathwayConfig: PathwayConfig;
  rollingConfig: RollingHorizonConfig;
  // Optional for backward compatibility — presets saved before these modes
  // were captured default to disabled.
  stochasticConfig?: StochasticConfig;
  securityConstrainedConfig?: SecurityConstrainedConfig;
  dayAheadConfig?: DayAheadConfig;
  retirementConfig?: RetirementConfig;
  capacityMarketConfig?: CapacityMarketConfig;
  procurementConfig?: ProcurementConfig;
  reserveConfig?: ReserveConfig;
  outageMcConfig?: OutageMcConfig;
  correlatedSamplingConfig?: CorrelatedSamplingConfig;
  rampConfig?: RampConfig;
  elccConfig?: ElccConfig;
  convergenceConfig?: ConvergenceConfig;
  lmpDecompositionConfig?: LmpDecompositionConfig;
  powerFlowConfig?: PowerFlowConfig;
  marketSimConfig?: MarketSimConfig;
  contingencyConfig?: ContingencyConfig;
  mgaConfig?: MgaConfig;
  merchantConfig?: MerchantConfig;
  bidStrategyConfig?: BidStrategyConfig;
  assetSwapConfig?: AssetSwapConfig;
  essConfig?: EssConfig;
  ppaConfig?: PpaConfig;
  demandResponseConfig?: DemandResponseConfig;
  ownerColumn?: string;
  financeConfig?: FinanceConfig;
  samplingConfig?: SamplingConfig;
  constraints: CustomConstraint[];
  modelOverrides?: ModelOverride[];
}): ScenarioPreset {
  return {
    id: input.id ?? createScenarioId(),
    label: input.label?.trim() || 'Scenario',
    notes: input.notes ?? '',
    snapshotStart: input.snapshotStart,
    snapshotEnd: input.snapshotEnd,
    snapshotWeight: input.snapshotWeight,
    carbonPrice: input.carbonPrice,
    carbonPriceSchedule: cloneSchedule(input.carbonPriceSchedule ?? []),
    discountRate: input.discountRate,
    forceLp: input.forceLp,
    enableLoadShedding: input.enableLoadShedding,
    loadSheddingCost: input.loadSheddingCost,
    pathwayConfig: clonePathwayConfig(input.pathwayConfig),
    rollingConfig: cloneRollingConfig(input.rollingConfig),
    stochasticConfig: cloneStochasticConfig(input.stochasticConfig ?? defaultStochasticConfig()),
    securityConstrainedConfig: cloneSclopfConfig(input.securityConstrainedConfig ?? defaultSclopfConfig()),
    reserveConfig: cloneReserveConfig(input.reserveConfig ?? defaultReserveConfig()),
    dayAheadConfig: { ...defaultDayAheadConfig(), ...input.dayAheadConfig },
    retirementConfig: cloneRetirementConfig(input.retirementConfig),
    capacityMarketConfig: cloneCapacityMarketConfig(input.capacityMarketConfig),
    procurementConfig: { ...defaultProcurementConfig(), ...input.procurementConfig },
    outageMcConfig: cloneOutageMcConfig(input.outageMcConfig ?? defaultOutageMcConfig()),
    correlatedSamplingConfig: cloneCorrelatedSamplingConfig(input.correlatedSamplingConfig ?? defaultCorrelatedSamplingConfig()),
    rampConfig: cloneRampConfig(input.rampConfig ?? defaultRampConfig()),
    elccConfig: cloneElccConfig(input.elccConfig ?? defaultElccConfig()),
    convergenceConfig: cloneConvergenceConfig(input.convergenceConfig ?? defaultConvergenceConfig()),
    lmpDecompositionConfig: cloneLmpDecompositionConfig(input.lmpDecompositionConfig ?? defaultLmpDecompositionConfig()),
    powerFlowConfig: clonePowerFlowConfig(input.powerFlowConfig ?? defaultPowerFlowConfig()),
    marketSimConfig: cloneMarketSimConfig(input.marketSimConfig ?? defaultMarketSimConfig()),
    contingencyConfig: cloneContingencyConfig(input.contingencyConfig ?? defaultContingencyConfig()),
    mgaConfig: cloneMgaConfig(input.mgaConfig ?? defaultMgaConfig()),
    merchantConfig: cloneMerchantConfig(input.merchantConfig ?? defaultMerchantConfig()),
    bidStrategyConfig: cloneBidStrategyConfig(input.bidStrategyConfig ?? defaultBidStrategyConfig()),
    assetSwapConfig: cloneAssetSwapConfig(input.assetSwapConfig ?? defaultAssetSwapConfig()),
    essConfig: cloneEssConfig(input.essConfig ?? defaultEssConfig()),
    ppaConfig: clonePpaConfig(input.ppaConfig ?? defaultPpaConfig()),
    demandResponseConfig: cloneDemandResponseConfig(input.demandResponseConfig ?? defaultDemandResponseConfig()),
    ownerColumn: (input.ownerColumn ?? defaultOwnerColumn()) || defaultOwnerColumn(),
    financeConfig: cloneFinanceConfig(input.financeConfig ?? defaultFinanceConfig()),
    samplingConfig: cloneSamplingConfig(input.samplingConfig ?? defaultSamplingConfig()),
    constraints: cloneConstraints(input.constraints),
    modelOverrides: cloneModelOverrides(input.modelOverrides),
  };
}

export function defaultScenarioCatalog(
  base: Omit<ScenarioPreset, 'id' | 'label' | 'notes' | 'modelOverrides'> & { modelOverrides?: ModelOverride[] },
): ScenarioCatalog {
  const scenario = buildScenarioPreset({
    ...base,
    id: 'scenario-base',
    label: 'Base case',
    notes: '',
  });
  return {
    activeScenarioId: scenario.id,
    scenarios: [scenario],
  };
}

function normalizeScenarioCatalog(catalog: ScenarioCatalog): ScenarioCatalog {
  if (catalog.scenarios.length === 0) {
    return { activeScenarioId: null, scenarios: [] };
  }
  const activeExists = catalog.activeScenarioId !== null
    && catalog.scenarios.some((scenario) => scenario.id === catalog.activeScenarioId);
  return {
    activeScenarioId: activeExists ? catalog.activeScenarioId : catalog.scenarios[0].id,
    scenarios: catalog.scenarios.map((scenario) => ({
      ...scenario,
      label: scenario.label.trim() || 'Scenario',
      notes: scenario.notes ?? '',
      carbonPriceSchedule: cloneSchedule(scenario.carbonPriceSchedule ?? []),
      pathwayConfig: clonePathwayConfig(scenario.pathwayConfig ?? defaultPathwayConfig()),
      rollingConfig: cloneRollingConfig(scenario.rollingConfig ?? defaultRollingConfig()),
      stochasticConfig: cloneStochasticConfig(scenario.stochasticConfig ?? defaultStochasticConfig()),
      securityConstrainedConfig: cloneSclopfConfig(scenario.securityConstrainedConfig ?? defaultSclopfConfig()),
      reserveConfig: cloneReserveConfig(scenario.reserveConfig ?? defaultReserveConfig()),
      dayAheadConfig: { ...defaultDayAheadConfig(), ...scenario.dayAheadConfig },
      retirementConfig: cloneRetirementConfig(scenario.retirementConfig),
      capacityMarketConfig: cloneCapacityMarketConfig(scenario.capacityMarketConfig),
      procurementConfig: { ...defaultProcurementConfig(), ...scenario.procurementConfig },
      outageMcConfig: cloneOutageMcConfig(scenario.outageMcConfig ?? defaultOutageMcConfig()),
      correlatedSamplingConfig: cloneCorrelatedSamplingConfig(scenario.correlatedSamplingConfig ?? defaultCorrelatedSamplingConfig()),
      rampConfig: cloneRampConfig(scenario.rampConfig ?? defaultRampConfig()),
      elccConfig: cloneElccConfig(scenario.elccConfig ?? defaultElccConfig()),
      convergenceConfig: cloneConvergenceConfig(scenario.convergenceConfig ?? defaultConvergenceConfig()),
      lmpDecompositionConfig: cloneLmpDecompositionConfig(scenario.lmpDecompositionConfig ?? defaultLmpDecompositionConfig()),
      powerFlowConfig: clonePowerFlowConfig(scenario.powerFlowConfig ?? defaultPowerFlowConfig()),
      marketSimConfig: cloneMarketSimConfig(scenario.marketSimConfig ?? defaultMarketSimConfig()),
      contingencyConfig: cloneContingencyConfig(scenario.contingencyConfig ?? defaultContingencyConfig()),
      mgaConfig: cloneMgaConfig(scenario.mgaConfig ?? defaultMgaConfig()),
      merchantConfig: cloneMerchantConfig(scenario.merchantConfig ?? defaultMerchantConfig()),
      bidStrategyConfig: cloneBidStrategyConfig(scenario.bidStrategyConfig ?? defaultBidStrategyConfig()),
      assetSwapConfig: cloneAssetSwapConfig(scenario.assetSwapConfig ?? defaultAssetSwapConfig()),
      essConfig: cloneEssConfig(scenario.essConfig ?? defaultEssConfig()),
      ppaConfig: clonePpaConfig(scenario.ppaConfig ?? defaultPpaConfig()),
      demandResponseConfig: cloneDemandResponseConfig(scenario.demandResponseConfig ?? defaultDemandResponseConfig()),
      ownerColumn: (scenario.ownerColumn ?? defaultOwnerColumn()) || defaultOwnerColumn(),
      financeConfig: cloneFinanceConfig(scenario.financeConfig ?? defaultFinanceConfig()),
      samplingConfig: cloneSamplingConfig(scenario.samplingConfig ?? defaultSamplingConfig()),
      constraints: cloneConstraints(scenario.constraints ?? []),
      modelOverrides: cloneModelOverrides(scenario.modelOverrides),
    })),
  };
}

export function readScenarioCatalogFromModel(model: WorkbookModel): ScenarioCatalog {
  const rows = model[SCENARIO_SHEET] ?? [];
  // A scenario without the end of its window runs to the last snapshot of the model (null: sheets read without their model).
  const snapshotCount = model.snapshots?.length || null;
  const scenarios = rows.map((row): ScenarioPreset | null => {
    const id = primitiveString(row.id as Primitive).trim();
    if (!id) return null;
    try {
      const payload = typeof row.json === 'string' && row.json.trim()
        ? JSON.parse(row.json)
        : {};
      return buildScenarioPreset({
        id,
        label: primitiveString(row.label as Primitive, payload.label ?? 'Scenario'),
        notes: primitiveString(row.notes as Primitive, payload.notes ?? ''),
        snapshotStart: primitiveNumber(payload.snapshotStart as Primitive, 0),
        snapshotEnd: primitiveNumber(payload.snapshotEnd as Primitive, snapshotCount),
        snapshotWeight: primitiveNumber(payload.snapshotWeight as Primitive, 1),
        carbonPrice: payload.carbonPrice === null ? null : primitiveNumber(payload.carbonPrice as Primitive, 0),
        carbonPriceSchedule: Array.isArray(payload.carbonPriceSchedule) ? payload.carbonPriceSchedule : [],
        discountRate: payload.discountRate === null ? null : primitiveNumber(payload.discountRate as Primitive, 0),
        forceLp: primitiveBoolean(payload.forceLp as Primitive, false),
        // Not stated: null, and the run takes the setting of the project (buildRunPayload).
        enableLoadShedding: payload.enableLoadShedding == null ? null : primitiveBoolean(payload.enableLoadShedding as Primitive, false),
        loadSheddingCost: primitiveNumber(payload.loadSheddingCost as Primitive, null),
        pathwayConfig: payload.pathwayConfig ?? defaultPathwayConfig(),
        rollingConfig: payload.rollingConfig ?? defaultRollingConfig(),
        stochasticConfig: payload.stochasticConfig ?? defaultStochasticConfig(),
        securityConstrainedConfig: payload.securityConstrainedConfig ?? defaultSclopfConfig(),
        reserveConfig: payload.reserveConfig ?? defaultReserveConfig(),
        dayAheadConfig: payload.dayAheadConfig ?? defaultDayAheadConfig(),
        retirementConfig: payload.retirementConfig ?? defaultRetirementConfig(),
        capacityMarketConfig: payload.capacityMarketConfig ?? defaultCapacityMarketConfig(),
        procurementConfig: payload.procurementConfig ?? defaultProcurementConfig(),
        outageMcConfig: payload.outageMcConfig ?? defaultOutageMcConfig(),
        correlatedSamplingConfig: payload.correlatedSamplingConfig ?? defaultCorrelatedSamplingConfig(),
        rampConfig: payload.rampConfig ?? defaultRampConfig(),
        elccConfig: payload.elccConfig ?? defaultElccConfig(),
        convergenceConfig: payload.convergenceConfig ?? defaultConvergenceConfig(),
        lmpDecompositionConfig: payload.lmpDecompositionConfig ?? defaultLmpDecompositionConfig(),
        powerFlowConfig: payload.powerFlowConfig ?? defaultPowerFlowConfig(),
        marketSimConfig: payload.marketSimConfig ?? defaultMarketSimConfig(),
        contingencyConfig: payload.contingencyConfig ?? defaultContingencyConfig(),
        mgaConfig: payload.mgaConfig ?? defaultMgaConfig(),
        merchantConfig: payload.merchantConfig ?? defaultMerchantConfig(),
        bidStrategyConfig: payload.bidStrategyConfig ?? defaultBidStrategyConfig(),
        assetSwapConfig: payload.assetSwapConfig ?? defaultAssetSwapConfig(),
        essConfig: payload.essConfig ?? defaultEssConfig(),
        ppaConfig: payload.ppaConfig ?? defaultPpaConfig(),
        demandResponseConfig: payload.demandResponseConfig ?? defaultDemandResponseConfig(),
        ownerColumn: payload.ownerColumn ?? payload.merchantConfig?.ownerColumn ?? defaultOwnerColumn(),
        financeConfig: payload.financeConfig ?? defaultFinanceConfig(),
        samplingConfig: payload.samplingConfig ?? defaultSamplingConfig(),
        constraints: Array.isArray(payload.constraints) ? payload.constraints : [],
        modelOverrides: Array.isArray(payload.modelOverrides) ? payload.modelOverrides : [],
      });
    } catch {
      return null;
    }
  }).filter((row): row is ScenarioPreset => !!row);

  const activeScenarioId =
    rows.find((row) => primitiveBoolean(row.active as Primitive, false))?.id as string | undefined;

  return normalizeScenarioCatalog({
    activeScenarioId: activeScenarioId ?? null,
    scenarios,
  });
}

export function writeScenarioCatalogToModel(
  model: WorkbookModel,
  catalog: ScenarioCatalog,
): WorkbookModel {
  const normalized = normalizeScenarioCatalog(catalog);
  const rows: GridRow[] = normalized.scenarios.map((scenario) => ({
    id: scenario.id,
    label: scenario.label,
    active: scenario.id === normalized.activeScenarioId,
    notes: scenario.notes,
    json: JSON.stringify({
      snapshotStart: scenario.snapshotStart,
      snapshotEnd: scenario.snapshotEnd,
      snapshotWeight: scenario.snapshotWeight,
      carbonPrice: scenario.carbonPrice,
      carbonPriceSchedule: scenario.carbonPriceSchedule,
      discountRate: scenario.discountRate,
      forceLp: scenario.forceLp,
      enableLoadShedding: scenario.enableLoadShedding,
      loadSheddingCost: scenario.loadSheddingCost,
      pathwayConfig: scenario.pathwayConfig,
      rollingConfig: scenario.rollingConfig,
      stochasticConfig: scenario.stochasticConfig,
      securityConstrainedConfig: scenario.securityConstrainedConfig,
      reserveConfig: scenario.reserveConfig,
      dayAheadConfig: scenario.dayAheadConfig,
      retirementConfig: scenario.retirementConfig,
      capacityMarketConfig: scenario.capacityMarketConfig,
      procurementConfig: scenario.procurementConfig,
      outageMcConfig: scenario.outageMcConfig,
      correlatedSamplingConfig: scenario.correlatedSamplingConfig,
      rampConfig: scenario.rampConfig,
      elccConfig: scenario.elccConfig,
      convergenceConfig: scenario.convergenceConfig,
      lmpDecompositionConfig: scenario.lmpDecompositionConfig,
      powerFlowConfig: scenario.powerFlowConfig,
      marketSimConfig: scenario.marketSimConfig,
      contingencyConfig: scenario.contingencyConfig,
      mgaConfig: scenario.mgaConfig,
      merchantConfig: scenario.merchantConfig,
      bidStrategyConfig: scenario.bidStrategyConfig,
      assetSwapConfig: scenario.assetSwapConfig,
      essConfig: scenario.essConfig,
      ppaConfig: scenario.ppaConfig,
      demandResponseConfig: scenario.demandResponseConfig,
      ownerColumn: scenario.ownerColumn,
      financeConfig: scenario.financeConfig,
      samplingConfig: scenario.samplingConfig,
      constraints: scenario.constraints,
      modelOverrides: scenario.modelOverrides,
    }),
  }));
  return {
    ...model,
    [SCENARIO_SHEET]: rows,
  };
}

export function sameScenarioCatalog(left: ScenarioCatalog, right: ScenarioCatalog): boolean {
  return JSON.stringify(normalizeScenarioCatalog(left)) === JSON.stringify(normalizeScenarioCatalog(right));
}
