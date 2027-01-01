/** Everything the sections read and write. `App` fills it once; a section takes what it needs. */
import type {
  AppliedConstraint,
  CarbonPriceScheduleEntry,
  CarbonScheduleProfile,
  ConvergenceConfig,
  CorrelatedSamplingConfig,
  CustomConstraint,
  PathwayConfig,
  ContingencyConfig,
  MarketSimConfig,
  PowerFlowConfig,
  MgaConfig,
  MerchantConfig,
  BidStrategyConfig,
  AssetSwapConfig,
  EssConfig,
  PpaConfig,
  DemandResponseConfig,
  ElccConfig,
  FinanceConfig,
  LmpDecompositionConfig,
  OutageMcConfig,
  Primitive,
  RampConfig,
  CapacityMarketConfig,
  ProcurementConfig,
  ProcurementPlanResult,
  SheetName,
  DayAheadConfig,
  RetirementConfig,
  ReserveConfig,
  RollingHorizonConfig,
  SamplingConfig,
  ScenarioCatalog,
  SecurityConstrainedConfig,
  StochasticConfig,
  ValuePoint,
  WorkbookModel,
} from 'app/types';
import type { DateFormat, SolveAcceptance, SolverType } from 'app/project_settings/logic/types';
import type { WorkbookFragment } from 'app/workbook/mergeFragment';
import type { BatchMode } from 'run/scenarios/ScenarioDiffTable';
import type { AdvancedSolveOptions } from 'app/project_settings/logic/advancedSolve';
import type { Limits } from 'app/project_settings/logic/limits';
import type { ModuleConfigKey, ModuleConfigs } from 'app/project_settings/logic/moduleConfigs';
import type { Thresholds } from 'app/project_settings/logic/thresholds';
import type { ForgeViewProps } from 'tools/forge/ForgeView';
import type { MarketSimViewProps } from 'structure/stages/market_clock/MarketSimView';
import type { QueueViewProps } from 'run/queue/QueueView';
import type { FileToolbarProps } from 'file/files/project_file/FileToolbar';
import type { ExternalModulesApi } from './external/useExternalModules';

export interface SectionProps {
  /** Open a section wherever it lives: its function, then the section on it. */
  onNavigate: (section: string) => void;
  model: WorkbookModel;

  // Scenarios
  scenarioCatalog: ScenarioCatalog;
  activeScenarioLabel: string | null;
  scenarioDirty: boolean;
  onSelectScenario: (scenarioId: string) => void;
  onCreateScenarioFromCurrent: () => void;
  onDuplicateScenario: () => void;
  onUpdateActiveScenarioFromCurrent: () => void;
  onDeleteScenario: () => void;
  onRenameScenario: (scenarioId: string, label: string) => void;
  onScenarioNotesChange: (scenarioId: string, notes: string) => void;
  /** Scenario difference table + batch runner (Run all in order / parallel). */
  maxConcurrency: number;
  batchBusy?: boolean;
  onScenarioCatalogChange: (catalog: ScenarioCatalog) => void;
  onRunBatch: (ids: string[], mode: BatchMode, concurrency: number) => void;
  onGoToComparison: () => void;

  // Run setup
  pathwayConfig: PathwayConfig;
  onPathwayConfigChange: (config: PathwayConfig) => void;
  rollingConfig: RollingHorizonConfig;
  onRollingConfigChange: (config: RollingHorizonConfig) => void;
  samplingConfig: SamplingConfig;
  onSamplingConfigChange: (config: SamplingConfig) => void;
  stochasticConfig: StochasticConfig;
  onStochasticConfigChange: (config: StochasticConfig) => void;
  sclopfConfig: SecurityConstrainedConfig;
  onSclopfConfigChange: (config: SecurityConstrainedConfig) => void;
  dayAheadConfig: DayAheadConfig;
  onDayAheadConfigChange: (config: DayAheadConfig) => void;
  retirementConfig: RetirementConfig;
  onRetirementConfigChange: (config: RetirementConfig) => void;
  capacityMarketConfig: CapacityMarketConfig;
  onCapacityMarketConfigChange: (config: CapacityMarketConfig) => void;
  procurementConfig: ProcurementConfig;
  onProcurementConfigChange: (config: ProcurementConfig) => void;
  /** The plan of the shown run; null when it did not solve a site. */
  procurementResult: ProcurementPlanResult | null;
  /** Add a row on this bus and open it in the Model editor. */
  onAddOnBus: (sheet: SheetName, bus: string) => void;
  /** Open "Add a composite" of a part with this bus. */
  onBuildOnBus: (tab: string, bus: string) => void;
  /** Put a conversion that was built (a heat pump, a CHP) into the model. */
  onApplyConversion: (fragment: WorkbookFragment, label: string) => void;
  reserveConfig: ReserveConfig;
  onReserveConfigChange: (config: ReserveConfig) => void;
  outageMcConfig: OutageMcConfig;
  onOutageMcConfigChange: (config: OutageMcConfig) => void;
  correlatedSamplingConfig: CorrelatedSamplingConfig;
  onCorrelatedSamplingConfigChange: (config: CorrelatedSamplingConfig) => void;
  rampConfig: RampConfig;
  onRampConfigChange: (config: RampConfig) => void;
  elccConfig: ElccConfig;
  onElccConfigChange: (config: ElccConfig) => void;
  convergenceConfig: ConvergenceConfig;
  onConvergenceConfigChange: (config: ConvergenceConfig) => void;
  lmpDecompositionConfig: LmpDecompositionConfig;
  onLmpDecompositionConfigChange: (config: LmpDecompositionConfig) => void;
  powerFlowConfig: PowerFlowConfig;
  onPowerFlowConfigChange: (config: PowerFlowConfig) => void;
  marketSimConfig: MarketSimConfig;
  onMarketSimConfigChange: (config: MarketSimConfig) => void;
  mgaConfig: MgaConfig;
  onMgaConfigChange: (config: MgaConfig) => void;
  merchantConfig: MerchantConfig;
  onMerchantConfigChange: (config: MerchantConfig) => void;
  bidStrategyConfig: BidStrategyConfig;
  onBidStrategyConfigChange: (config: BidStrategyConfig) => void;
  assetSwapConfig: AssetSwapConfig;
  onAssetSwapConfigChange: (config: AssetSwapConfig) => void;
  essConfig: EssConfig;
  onEssConfigChange: (config: EssConfig) => void;
  ppaConfig: PpaConfig;
  onPpaConfigChange: (config: PpaConfig) => void;
  demandResponseConfig: DemandResponseConfig;
  onDemandResponseConfigChange: (config: DemandResponseConfig) => void;
  modelCarriers: string[];
  modelBuses: string[];
  merchantOwners: string[];
  ownerColumn: string;
  onOwnerColumnChange: (column: string) => void;
  financeConfig: FinanceConfig;
  onFinanceConfigChange: (config: FinanceConfig) => void;
  contingencyConfig: ContingencyConfig;
  onContingencyConfigChange: (config: ContingencyConfig) => void;
  maxSnapshots: number;
  snapshotStart: number;
  snapshotEnd: number;
  snapshotWeight: number;
  onSnapshotStartChange: (v: number) => void;
  onSnapshotEndChange: (v: number) => void;
  onSnapshotWeightChange: (v: number) => void;
  /** Resample the working workbook to `hours` (a visible Model → Time → Temporal clustering transform). */
  onApplyResolution?: (hours: number) => Promise<void> | void;
  /** Fill the snapshot weightings from the timestamp spacing (visible workbook action). */
  onSetWeightingsFromSpacing?: () => Promise<void> | void;
  /** Rolling horizon: write the cyclic storage flags false (visible workbook step). */
  onMakeNonCyclic?: () => Promise<void> | void;
  /** Visible server-side steps (demand-response rows, relax maintenance, carbon preview) read and write the SESSION
   *  workbook: push the working model first (`onSessionSync`), pull it back after a write (`onSessionReload`). */
  onSessionSync?: () => Promise<void>;
  onSessionReload?: () => Promise<void>;
  carbonPrice: number | null;
  onCarbonPriceChange: (v: number | null) => void;
  carbonPriceSchedule: CarbonPriceScheduleEntry[];
  onCarbonPriceScheduleChange: (next: CarbonPriceScheduleEntry[]) => void;
  carbonLibrary: CarbonScheduleProfile[];
  onCarbonLibraryChange: (next: CarbonScheduleProfile[]) => void;
  carbonCheck: { emittingGenerators: number; hasCo2Column: boolean; totalGenerators: number };
  currencySymbol: string;
  lineCount: number;
  transformerCount: number;
  /** Last run's cleared system price series — feeds the Procurement surface. */
  priceSeries?: ValuePoint[] | null;
  /** Last run's total dispatch (≈ load) per snapshot — for a load-shaped procurement profile. */
  loadShape?: number[] | null;
  /** Hours that each snapshot of the last run stands for. */
  snapshotHours?: number[] | null;

  // Constraints
  constraints: CustomConstraint[];
  onConstraintsChange: (next: CustomConstraint[]) => void;
  customDsl: string;
  onCustomDslChange: (text: string) => void;
  appliedConstraints?: AppliedConstraint[];
  onUpdateRow: (sheet: 'global_constraints' | 'carriers' | 'generators', rowIndex: number, key: string, value: Primitive) => void;
  onAddRow: (sheet: 'global_constraints') => void;
  onDeleteRow: (sheet: 'global_constraints', rowIndex: number) => void;

  // App preferences
  dateFormat: DateFormat;
  onDateFormatChange: (f: DateFormat) => void;
  currencyCode: string;
  onCurrencyChange: (code: string, symbol: string) => void;
  discountRate: number | null;
  onDiscountRateChange: (v: number | null) => void;
  /** Called after a Forge action changed the working model on the server (e.g. Fill discount rate), so the
   *  editor re-reads it. */
  onWorkbookChanged?: () => void;
  enableLoadShedding: boolean;
  onEnableLoadSheddingChange: (v: boolean) => void;
  loadSheddingCost: number | null;
  onLoadSheddingCostChange: (v: number | null) => void;
  showExperimental: boolean;
  onShowExperimentalChange: (v: boolean) => void;
  solverThreads: number;
  solverType: SolverType;
  solveAcceptance: SolveAcceptance;
  objectiveAutoScale: boolean;
  backend: string;
  onBackendChange: (v: string) => void;
  advancedSolve?: AdvancedSolveOptions;
  onAdvancedSolveChange: (v: AdvancedSolveOptions) => void;
  limits?: Limits;
  onLimitsChange: (v: Limits) => void;
  moduleConfigs?: { [K in ModuleConfigKey]?: Partial<ModuleConfigs[K]> };
  onModuleConfigChange: <K extends ModuleConfigKey>(key: K, value: Partial<ModuleConfigs[K]>) => void;
  thresholds?: Thresholds;
  onThresholdsChange: (v: Thresholds) => void;
  queuePollSeconds: number | null;
  onSolverThreadsChange: (v: number) => void;
  onSolverTypeChange: (v: SolverType) => void;
  onSolveAcceptanceChange: (v: SolveAcceptance) => void;
  onObjectiveAutoScaleChange: (v: boolean) => void;
  onQueuePollSecondsChange: (v: number | null) => void;
  onCarrierColorChange: (rowIndex: number, color: string) => void;
  onCarrierReorder: (fromIndex: number, toIndex: number) => void;
  /** External tab-modules (installed from a directory/.zip) — see
   *  src/app/shell/tabs/external. */
  externalModules: ExternalModulesApi;

  // Screens that several parts take a piece of
  forge: ForgeViewProps;
  market: MarketSimViewProps;
  queue: QueueViewProps;
  files: FileToolbarProps;
}
