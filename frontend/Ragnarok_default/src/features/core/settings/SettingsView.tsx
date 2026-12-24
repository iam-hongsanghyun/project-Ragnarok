/**
 * Settings view — left section nav + active section editor.
 *
 * The view file is intentionally a thin shell: it owns layout + the
 * section enum, nothing else. Each section is one file in the `sections/`
 * folder of the feature it belongs to (`features/<group>/<feature>/sections/`).
 */
import React from 'react';
import { usePersistedState } from 'app/hooks/usePersistedState';
import { ResizablePanels } from 'app/shell/ResizablePanels';
import { LeftRail } from 'app/components/primitives';
import {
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
import { DateFormat, SolveAcceptance, SolverType } from 'settings/useSettings';
import { SettingProblemsNote } from 'settings/SettingProblems';

import { snapshotTimestamps } from 'structure/horizon/logic/snapshotWindow';
import { ScenariosSection } from 'run/scenarios/sections/Scenarios';
import type { BatchMode } from 'run/scenarios/ScenarioDiffTable';
import { WindowSection } from 'structure/horizon/sections/Window';
import { workbookResolution } from 'model/time/logic/resolution';
import { CarbonSection } from 'policy/carbon/carbon_pricing/sections/Carbon';
import { AnnualBudgetsSection } from 'policy/limits/annual_budgets/sections/AnnualBudgets';
import { PlanningSection } from 'structure/horizon/sections/Planning';
import { DayAheadSection } from 'structure/day_ahead/sections/DayAhead';
import { RollingSection } from 'structure/horizon/sections/Rolling';
import { StochasticSection } from 'structure/horizon/stochastic/sections/Stochastic';
import { SclopfSection } from 'network/security/sections/Sclopf';
import { CapacityMarketSection } from 'market/capacity/sections/CapacityMarket';
import { ReserveSection } from 'market/reserves/sections/Reserve';
import { RetirementSection } from 'app/retirement/sections/Retirement';
import { OutageMcSection } from 'analysis/reliability/sections/OutageMc';
import { CorrelatedSamplingSection } from 'analysis/reliability/sections/CorrelatedSampling';
import { RampSection } from 'generation/plants/sections/Ramp';
import { ElccSection } from 'analysis/reliability/sections/Elcc';
import { ConvergenceSection } from 'analysis/reliability/sections/Convergence';
import { LmpDecompositionSection } from 'analysis/prices/sections/LmpDecomposition';
import { PowerFlowSection } from 'network/security/sections/PowerFlow';
import { MarketSimulationSection } from 'market/rules/sections/MarketSimulation';
import { ContingencySection } from 'network/security/sections/Contingency';
import { MgaSection } from 'structure/horizon/sections/Mga';
import { MerchantSection } from 'analysis/bidding/sections/Merchant';
import { BiddingSection } from 'analysis/bidding/sections/Bidding';
import { AssetSwapSection } from 'analysis/company/sections/AssetSwap';
import { EssSection } from 'analysis/company/sections/Ess';
import { PpaSection } from 'analysis/contracts/sections/Ppa';
import { DemandResponseSection } from 'demand/flexible/sections/DemandResponse';
import { PollutantsSection } from 'policy/carbon/emissions/sections/Pollutants';
import { FuelContractsSection } from 'market/fuel/sections/FuelContracts';
import { EvFleetsSection } from 'demand/ev/sections/EvFleets';
import { DecisionsSection } from 'analysis/company/sections/Decisions';
import { FlexibilityValue } from 'demand/flexible/sections/FlexibilityValue';
import { ProcurementSection } from 'analysis/contracts/procurement/sections/Procurement';
import { CompanySection } from 'analysis/company/sections/Company';
import { StandardConstraintsSection, AdvancedConstraintsSection } from 'policy/constraints/sections/Constraints';
import { AppearanceSection } from 'settings/sections/Appearance';
import { ProjectDefaultsSection } from 'settings/sections/ProjectDefaults';
import { SolverSection } from 'run/queue/options/sections/Solver';
import type { AdvancedSolveOptions } from 'run/queue/options/logic/advancedSolve';
import type { Limits } from 'app/project_settings/logic/limits';
import { LimitsSection } from 'settings/sections/Limits';
import { ApiKeysSection } from 'settings/sections/ApiKeys';
import { ModulesSection } from 'plugins/sections/Modules';
import { SessionsSection } from 'app/session/sections/Sessions';
import { RiskTwoStageSection } from 'structure/horizon/sections/RiskTwoStage';
import { IterativeExpansionSection } from 'network/expansion/sections/IterativeExpansion';
import { CofiringSection } from 'generation/plants/sections/Cofiring';

type SectionId =
  | 'scenarios'
  | 'window'
  | 'carbon'
  | 'pollutants'
  | 'fuelContracts'
  | 'annualBudgets'
  | 'planning'
  | 'rolling'
  | 'dayAhead'
  | 'retirement'
  | 'capacityMarket'
  | 'demandResponse'
  | 'evFleets'
  | 'stochastic'
  | 'sclopf'
  | 'riskTwoStage'
  | 'iterativeExpansion'
  | 'cofiring'
  | 'reserve'
  | 'outageMc'
  | 'correlatedSampling'
  | 'ramp'
  | 'elcc'
  | 'convergence'
  | 'lmpDecomposition'
  | 'powerflow'
  | 'marketsim'
  | 'contingency'
  | 'mga'
  | 'decisions'
  | 'procurement'
  | 'merchant'
  | 'bidding'
  | 'assetSwap'
  | 'ess'
  | 'ppa'
  | 'company'
  | 'constraints'
  | 'constraintsAdvanced'
  | 'appearance'
  | 'projectDefaults'
  | 'limits'
  | 'apiKeys'
  | 'modules'
  | 'sessions'
  | 'solver';

type SectionGroup = 'Setup' | 'Solve' | 'Data' | 'App' | 'Market' | 'Policy' | 'Analysis';

interface Section {
  id: SectionId;
  label: string;
  group: SectionGroup;
}

// Order across the three views. Technical (Settings) shows Setup/Solve/Data/App;
// Market & Policy shows Market/Policy (inputs that change the solve); Post-analysis
// shows Analysis (tools that read results but don't change the solve).
const GROUPS: SectionGroup[] = ['Setup', 'Solve', 'Data', 'App', 'Market', 'Policy', 'Analysis'];
const TECHNICAL_GROUPS: SectionGroup[] = ['Setup', 'Solve', 'Data', 'App'];
const MARKET_GROUPS: SectionGroup[] = ['Market', 'Policy'];
const ANALYSIS_GROUPS: SectionGroup[] = ['Analysis'];

const SECTIONS: Section[] = [
  // Setup — what scenario and time span we're solving over
  { id: 'scenarios',  label: 'Scenarios',           group: 'Setup' },
  { id: 'window',     label: 'Simulation window',   group: 'Setup' },
  { id: 'planning',   label: 'Multi-year planning', group: 'Setup' },
  { id: 'rolling',    label: 'Rolling horizon',     group: 'Setup' },
  { id: 'dayAhead',   label: 'Day-ahead and real time', group: 'Setup' },
  { id: 'retirement', label: 'Economic retirement', group: 'Setup' },
  { id: 'capacityMarket', label: 'Capacity market', group: 'Setup' },
  { id: 'demandResponse', label: 'Demand response',  group: 'Setup' },
  { id: 'evFleets',   label: 'EV fleets',           group: 'Setup' },
  // Policy — economic / regulatory assumptions imposed on the model
  { id: 'carbon',             label: 'Carbon price',          group: 'Policy' },
  { id: 'pollutants',         label: 'SOx, NOx and dust',     group: 'Policy' },
  { id: 'fuelContracts',      label: 'Fuel contracts',        group: 'Market' },
  { id: 'annualBudgets',      label: 'Annual budgets',        group: 'Policy' },
  { id: 'constraints',        label: 'Standard Constraints',  group: 'Policy' },
  { id: 'constraintsAdvanced', label: 'Advanced Constraints', group: 'Policy' },
  // Solve — how the optimiser is run
  { id: 'stochastic', label: 'Stochastic',                    group: 'Solve' },
  { id: 'sclopf',     label: 'Security-constrained (SCLOPF)',  group: 'Solve' },
  { id: 'riskTwoStage', label: 'Risk (CVaR) and two-stage',     group: 'Solve' },
  { id: 'iterativeExpansion', label: 'Iterative expansion',    group: 'Solve' },
  { id: 'cofiring',   label: 'Gas + H2 co-firing',             group: 'Solve' },
  { id: 'reserve',    label: 'Operating reserve',              group: 'Solve' },
  { id: 'outageMc',   label: 'Outage Monte Carlo',             group: 'Solve' },
  { id: 'correlatedSampling', label: 'Correlated sampling',    group: 'Solve' },
  { id: 'ramp',       label: 'Ramp-rate limits',               group: 'Solve' },
  { id: 'elcc',       label: 'ELCC / capacity credit',         group: 'Solve' },
  { id: 'convergence', label: 'Convergence sampling',          group: 'Solve' },
  { id: 'lmpDecomposition', label: 'LMP decomposition',        group: 'Solve' },
  { id: 'powerflow', label: 'Power flow',                     group: 'Solve' },
  { id: 'marketsim', label: 'Market simulation',               group: 'Solve' },
  { id: 'contingency', label: 'N-1 contingency',              group: 'Solve' },
  { id: 'mga',        label: 'Near-optimal (MGA)',            group: 'Solve' },
  { id: 'solver',     label: 'Solver',                        group: 'Solve' },
  // Market — inputs that change the solve: re-solving what-if workflows.
  { id: 'assetSwap',  label: 'Asset swap (repowering)',       group: 'Market' },
  { id: 'ess',        label: 'ESS business case',             group: 'Market' },
  // Analysis (Post-analysis tab) — read the optimisation results, don't change
  // the base solve: decision use-cases, procurement, ownership & market-behaviour.
  { id: 'decisions',  label: 'Decisions (use cases)',         group: 'Analysis' },
  { id: 'procurement', label: 'Procurement strategy',         group: 'Analysis' },
  { id: 'company',    label: 'Company / ownership',           group: 'Analysis' },
  { id: 'merchant',   label: 'Merchant (price-taker)',        group: 'Analysis' },
  { id: 'bidding',    label: 'Bid strategy (market power)',   group: 'Analysis' },
  { id: 'ppa',        label: 'PPA contract',                  group: 'Analysis' },
  // Data — external-source credentials
  { id: 'apiKeys',    label: 'API keys',                      group: 'Data' },
  // App — workspace preferences
  { id: 'appearance',      label: 'Appearance',       group: 'App' },
  { id: 'projectDefaults', label: 'Project defaults', group: 'App' },
  { id: 'limits',          label: 'Limits',           group: 'App' },
  { id: 'modules',         label: 'External modules', group: 'App' },
  { id: 'sessions',        label: 'Sessions',         group: 'App' },
];

export interface SettingsViewProps {
  /** `settings` = technical (Setup/Solve/Data/App); `market` = Market/Policy
   *  (inputs that change the solve); `analysis` = Post-analysis (reads results). */
  variant?: 'settings' | 'market' | 'analysis';
  /** Navigate to a section that lives in a different tab (host switches tab). */
  onNavigateExternal?: (section: string) => void;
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
  /** Resample the working workbook to `hours` (a visible Forge → Temporal transform). */
  onApplyResolution?: (hours: number) => Promise<void> | void;
  /** Fill the snapshot weightings from the timestamp spacing (visible workbook action). */
  onSetWeightingsFromSpacing?: () => Promise<void> | void;
  /** Rolling horizon: write the cyclic storage flags false (visible workbook step). */
  onMakeNonCyclic?: () => Promise<void> | void;
  /** Visible server-side steps (demand-response rows, relax maintenance, carbon preview) read and write the SESSION
   *  workbook: push the working model first (`onSessionSync`), pull it back after a write (`onSessionReload`). */
  onSessionSync?: () => Promise<void>;
  onSessionReload?: () => Promise<void>;
  carbonPrice: number;
  onCarbonPriceChange: (v: number) => void;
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

  // Constraints
  constraints: CustomConstraint[];
  onConstraintsChange: (next: CustomConstraint[]) => void;
  customDsl: string;
  onCustomDslChange: (text: string) => void;
  appliedConstraints?: AppliedConstraint[];
  onUpdateRow: (sheet: 'global_constraints' | 'carriers', rowIndex: number, key: string, value: Primitive) => void;
  onAddRow: (sheet: 'global_constraints') => void;
  onDeleteRow: (sheet: 'global_constraints', rowIndex: number) => void;

  // App preferences
  dateFormat: DateFormat;
  onDateFormatChange: (f: DateFormat) => void;
  currencyCode: string;
  onCurrencyChange: (code: string, symbol: string) => void;
  discountRate: number;
  onDiscountRateChange: (v: number) => void;
  /** Called after a Forge action changed the working model on the server (e.g. Fill discount rate), so the
   *  editor re-reads it. */
  onWorkbookChanged?: () => void;
  enableLoadShedding: boolean;
  onEnableLoadSheddingChange: (v: boolean) => void;
  loadSheddingCost: number;
  onLoadSheddingCostChange: (v: number) => void;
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
  queuePollSeconds: number;
  onSolverThreadsChange: (v: number) => void;
  onSolverTypeChange: (v: SolverType) => void;
  onSolveAcceptanceChange: (v: SolveAcceptance) => void;
  onObjectiveAutoScaleChange: (v: boolean) => void;
  onQueuePollSecondsChange: (v: number) => void;
  onCarrierColorChange: (rowIndex: number, color: string) => void;
  onCarrierReorder: (fromIndex: number, toIndex: number) => void;
  /** External tab-modules (installed from a directory/.zip) — see
   *  src/app/shell/tabs/external. */
  externalModules: import('app/shell/tabs/external/useExternalModules').ExternalModulesApi;
}

export function SettingsView(props: SettingsViewProps) {
  const variant = props.variant ?? 'settings';
  const allowedGroups =
    variant === 'market' ? MARKET_GROUPS :
    variant === 'analysis' ? ANALYSIS_GROUPS :
    TECHNICAL_GROUPS;
  const groups = GROUPS.filter((g) => allowedGroups.includes(g));
  // Default to the first section of the first shown group.
  const firstSection = (SECTIONS.find((s) => s.group === groups[0]) ?? SECTIONS[0]).id;

  const persistKey =
    variant === 'market' ? 'ui:market-section' :
    variant === 'analysis' ? 'ui:analysis-section' :
    'ui:settings-section';
  const [stored, setSection] = usePersistedState<SectionId>(persistKey, firstSection);
  // Guard: if the persisted section belongs to another view, fall back to the
  // first section of this one (so each tab always shows a valid section).
  const section = SECTIONS.some((s) => s.id === stored && allowedGroups.includes(s.group))
    ? stored
    : firstSection;

  // Navigation from the Decisions launcher: if the target lives in this tab,
  // switch section locally; otherwise ask the host (App) to switch tab too.
  const navigate = (target: SectionId) => {
    const meta = SECTIONS.find((s) => s.id === target);
    if (meta && allowedGroups.includes(meta.group)) setSection(target);
    else props.onNavigateExternal?.(target);
  };

  const title =
    variant === 'market' ? 'Market & Policy' :
    variant === 'analysis' ? 'Post-analysis' :
    'Settings';

  return (
    <ResizablePanels id="settings-rail" direction="horizontal" className="settings-view" initialSizes={[20, 80]} minSize={180}>
      <LeftRail
        title={title}
        ariaLabel={`${title} sections`}
        className="settings-section-nav"
      >
        {groups.map((g) => (
          <div key={g} className="settings-nav-group">
            <div className="settings-nav-group-title">{g}</div>
            {SECTIONS.filter((s) => s.group === g).map((s) => (
              <button
                key={s.id}
                data-settings-section={s.id}
                className={`settings-nav-item${section === s.id ? ' settings-nav-item--active' : ''}`}
                onClick={() => setSection(s.id)}
              >
                {s.label}
              </button>
            ))}
          </div>
        ))}
      </LeftRail>

      <main className="settings-section-main">
        <SettingProblemsNote
          section={section}
          label={(id) => SECTIONS.find((s) => s.id === id)?.label ?? id}
          onOpen={(id) => navigate(id as SectionId)}
        />
        {section === 'scenarios'      && <ScenariosSection {...props} />}
        {section === 'window'         && <WindowSection {...props} snapshotTimestamps={snapshotTimestamps(props.model.snapshots)} resolution={workbookResolution(props.model.snapshots)} />}
        {section === 'carbon'         && <CarbonSection {...props} />}
        {section === 'fuelContracts'  && <FuelContractsSection model={props.model} onSessionSync={props.onSessionSync} onSessionReload={props.onSessionReload} />}
        {section === 'pollutants'     && <PollutantsSection model={props.model} onSessionSync={props.onSessionSync} onSessionReload={props.onSessionReload} />}
        {section === 'annualBudgets'  && <AnnualBudgetsSection />}
        {section === 'planning'       && <PlanningSection {...props} />}
        {section === 'rolling'        && <RollingSection {...props} />}
        {section === 'dayAhead'       && <DayAheadSection {...props} />}
        {section === 'retirement'     && <RetirementSection {...props} />}
        {section === 'capacityMarket' && <CapacityMarketSection {...props} />}
        {section === 'stochastic'     && <StochasticSection {...props} />}
        {section === 'sclopf'         && <SclopfSection {...props} />}
        {section === 'riskTwoStage'   && <RiskTwoStageSection {...props} />}
        {section === 'iterativeExpansion' && <IterativeExpansionSection {...props} />}
        {section === 'cofiring'       && <CofiringSection {...props} />}
        {section === 'reserve'        && <ReserveSection {...props} />}
        {section === 'outageMc'       && <OutageMcSection {...props} />}
        {section === 'correlatedSampling' && <CorrelatedSamplingSection {...props} />}
        {section === 'ramp'           && <RampSection {...props} />}
        {section === 'elcc'           && <ElccSection {...props} />}
        {section === 'convergence'    && <ConvergenceSection {...props} />}
        {section === 'lmpDecomposition' && <LmpDecompositionSection {...props} />}
        {section === 'powerflow'      && <PowerFlowSection {...props} />}
        {section === 'marketsim'      && <MarketSimulationSection {...props} />}
        {section === 'contingency'    && <ContingencySection {...props} />}
        {section === 'mga'            && <MgaSection {...props} />}
        {section === 'company'        && <CompanySection {...props} />}
        {section === 'merchant'       && <MerchantSection {...props} />}
        {section === 'bidding'        && <BiddingSection {...props} />}
        {section === 'assetSwap'      && <AssetSwapSection {...props} />}
        {section === 'ess'            && <EssSection {...props} />}
        {section === 'ppa'            && <PpaSection {...props} />}
        {section === 'demandResponse' && <DemandResponseSection {...props} />}
        {section === 'evFleets'       && <EvFleetsSection model={props.model} onSessionSync={props.onSessionSync} onSessionReload={props.onSessionReload} />}
        {section === 'decisions'      && <DecisionsSection {...props} onNavigate={(s) => navigate(s as SectionId)} />}
        {section === 'procurement'    && (
          <>
            <ProcurementSection priceSeries={props.priceSeries ?? null} loadShape={props.loadShape ?? null} currency={props.currencySymbol} />
            <FlexibilityValue />
          </>
        )}
        {section === 'constraints'    && <StandardConstraintsSection {...props} />}
        {section === 'constraintsAdvanced' && <AdvancedConstraintsSection {...props} />}
        {section === 'appearance'     && <AppearanceSection {...props} />}
        {section === 'projectDefaults' && <ProjectDefaultsSection {...props} />}
        {section === 'apiKeys'        && <ApiKeysSection />}
        {section === 'limits'         && <LimitsSection {...props} />}
        {section === 'modules'        && <ModulesSection externalModules={props.externalModules} />}
        {section === 'sessions'       && <SessionsSection />}
        {section === 'solver'         && <SolverSection {...props} />}
      </main>
    </ResizablePanels>
  );
}
