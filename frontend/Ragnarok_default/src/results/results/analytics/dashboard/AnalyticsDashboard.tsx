/**
 * Analytics dashboard — wires PyPSA-specific cards into the generic
 * Dashboard grid plus a toolbar for layout edit / save / load.
 *
 * Card kinds supported:
 *   chart  · map  · notes  · kpi-strip  · duration-curve  ·
 *   merit-order · co2-shadow · emissions-breakdown ·
 *   capacity-expansion · capacity-by-period · carrier-analysis ·
 *   load-analysis · stochastic-scenarios
 *
 * The same component renders both the Analytics and Result sub-tabs;
 * the parent picks the storage key and the default preset.
 */
import React, { useEffect, useRef, useState } from 'react';
import { LatLngBoundsExpression } from 'leaflet';
import {
  AnalyticsFocus,
  ChartSectionConfig,
  GridRow,
  RunResults,
  TimeSeriesRow,
  TimeSeriesSeries,
  WorkbookModel,
} from 'app/types';
import { EMPTY_METRIC_KEY } from 'app/constants';
import { useDialog } from 'app/components/Dialog';
import { UserDefinedChartCard } from 'results/results/analytics/cards/UserDefinedChartCard';
import { AnalyticsMapCard } from '../cards/AnalyticsMapCard';
import { KpiStripCard } from 'results/results/analytics/cards/KpiStripCard';
import { MeritOrderCard } from 'results/results/analytics/cards/MeritOrderCard';
import { Co2ShadowCard } from 'results/results/analytics/cards/Co2ShadowCard';
import { GeneratorEconomicsCard } from 'results/results/analytics/cards/GeneratorEconomicsCard';
import { StatisticsCard } from 'results/results/analytics/cards/StatisticsCard';
import { NearOptimalCard } from 'structure/horizon/cards/NearOptimalCard';
import { MerchantCard } from 'results/analysis/bidding/cards/MerchantCard';
import { CompanyBreakdownCard } from 'results/analysis/company/cards/CompanyBreakdownCard';
import { CompanyFinanceCard } from 'results/analysis/company/cards/CompanyFinanceCard';
import { CompanyStatementCard } from 'results/analysis/company/cards/CompanyStatementCard';
import { CompanyComparisonCard } from 'results/analysis/company/cards/CompanyComparisonCard';
import { TransitionRiskCard } from 'results/analysis/company/cards/TransitionRiskCard';
import { AdequacyCard } from 'results/analysis/reliability/cards/AdequacyCard';
import { RawSheetsCard } from 'results/results/analytics/cards/RawSheetsCard';
import { PriceFormationCard } from 'results/analysis/prices/cards/PriceFormationCard';
import { CommitmentCard } from 'results/results/analytics/cards/CommitmentCard';
import { PiecewiseCard } from 'model/editor/piecewise/cards/PiecewiseCard';
import { ServerDurationCurveCard } from 'results/results/analytics/cards/ServerDurationCurveCard';
import { SetpointDualsCard } from 'results/results/analytics/cards/SetpointDualsCard';
import { MaintenanceCard } from 'component/generation/outages/cards/MaintenanceCard';
import { PhaseShiftersCard } from 'component/network/security/cards/PhaseShiftersCard';
import { BidStrategyCard } from 'results/analysis/bidding/cards/BidStrategyCard';
import { OptimalBidCard } from 'results/analysis/bidding/cards/OptimalBidCard';
import { AssetSwapCard } from 'results/analysis/company/cards/AssetSwapCard';
import { EssCard } from 'results/analysis/company/cards/EssCard';
import { PpaCard } from 'results/analysis/contracts/cards/PpaCard';
import { EnergyBalanceCard } from 'results/results/analytics/cards/EnergyBalanceCard';
import { DemandResponseCard } from 'component/demand/flexible/cards/DemandResponseCard';
import { EvFleetsCard } from 'component/demand/ev/cards/EvFleetsCard';
import { FlexDemandCard } from 'component/demand/flexible/cards/FlexDemandCard';
import { PriceElasticCard } from 'component/demand/flexible/cards/PriceElasticCard';
import { PowerFlowCard } from 'component/network/security/cards/PowerFlowCard';
import { MarketSimulationCard } from 'market/market/rules/cards/MarketSimulationCard';
import { MarketParticipantsCard } from 'market/market/rules/cards/MarketParticipantsCard';
import { AuctionBookCard } from 'market/market/rules/cards/AuctionBookCard';
import { StrategicBiddingCard } from 'results/analysis/bidding/cards/StrategicBiddingCard';
import { ContingencyCard } from 'component/network/security/cards/ContingencyCard';
import { DayAheadCard } from 'market/market/day_ahead/cards/DayAheadCard';
import { CapacityMarketCard } from 'market/market/capacity/cards/CapacityMarketCard';
import { RetirementCard } from 'app/retirement/cards/RetirementCard';
import { ReserveCard } from 'market/market/reserves/cards/ReserveCard';
import { OutageMcCard } from 'results/analysis/reliability/cards/OutageMcCard';
import { CorrelatedSamplingCard } from 'results/analysis/reliability/cards/CorrelatedSamplingCard';
import { RampCard } from 'results/results/analytics/cards/RampCard';
import { ElccCard } from 'results/analysis/reliability/cards/ElccCard';
import { ConvergenceCard } from 'results/analysis/reliability/cards/ConvergenceCard';
import { LmpDecompositionCard } from 'results/analysis/prices/cards/LmpDecompositionCard';
import { PollutantsCard } from 'market/policy/carbon/emissions/cards/PollutantsCard';
import { AuctionCard } from 'market/market/rules/cards/AuctionCard';
import { ProcurementCard } from 'market/procurement/cards/ProcurementCard';
import { FuelContractsCard } from 'market/market/fuel/cards/FuelContractsCard';
import { EmissionsBreakdownCard } from 'market/policy/carbon/emissions/cards/EmissionsBreakdownCard';
import { CapacityExpansionCard } from 'results/results/analytics/cards/CapacityExpansionCard';
import { CapacityByPeriodCard } from 'results/results/analytics/cards/CapacityByPeriodCard';
import { PathwayOverviewCard } from 'results/results/analytics/cards/PathwayOverviewCard';
import { AnnualBudgetsCard } from 'market/policy/limits/annual_budgets/cards/AnnualBudgetsCard';
import { CompositesCard } from 'app/composites/cards/CompositesCard';
import { CostBreakdownCard } from 'results/results/analytics/cards/CostBreakdownCard';
import { CarrierAnalysisCard } from 'results/results/analytics/cards/CarrierAnalysisCard';
import { LoadAnalysisCard } from 'results/results/analytics/cards/LoadAnalysisCard';
import { StochasticScenariosCard } from 'structure/horizon/stochastic/cards/StochasticScenariosCard';
import { Dashboard, newId } from './Dashboard';
import { Card, DashboardLayout, PivotChartConfig } from 'results/results/analytics/logic/dashboard/types';
import { useDashboardLayout } from './useDashboardLayout';
import { PRESETS } from 'results/results/analytics/logic/dashboard/presets';
import { effectiveEndIndex, fullRunTimeline } from 'results/results/history/api';
import { fetchRunAnalysis, type AssetKind } from 'results/results/analytics/api/resultsDerived';
import { useExperimentalSwitch } from 'app/project_settings/ExperimentalSwitch';
import { useAsync } from 'app/hooks/useAsync';
import { PivotChartCard } from 'results/results/analytics/cards/PivotChartCard';
import { pivotSeriesSheet } from 'results/results/analytics/logic/pivot';

const DEFAULT_LAYOUT: DashboardLayout = { rows: [], cards: [] };

/** Human-readable label for a chart card based on its focus + metric. */
// Bloomberg-style auto-titles: a category prefix (the desk / panel a trader
// would scan for) followed by the specific series. Rendered uppercase by CSS.
const SYSTEM_METRIC_LABEL: Record<string, string> = {
  dispatch:          'Generation · Dispatch by carrier',
  dispatch_by_gen:   'Generation · Dispatch by unit',
  curtailment:       'Generation · Curtailment by carrier',
  load:              'Demand · System load',
  system_price:      'Price · Marginal (SMP)',
  system_emissions:  'Emissions · System CO₂',
  storage_power:     'Storage · Charge / discharge',
  storage_state:     'Storage · State of charge',
  storage_soc_by_carrier: 'Storage · SoC by carrier',
};

const FOCUS_TYPE_LABEL: Record<string, string> = {
  system:         'System',
  generator:      'Generator',
  bus:            'Bus',
  storageUnit:    'Storage unit',
  store:          'Store',
  branch:         'Branch',
  process:        'Process',
  shuntImpedance: 'Shunt impedance',
};

function chartCardTitle(cfg: ChartSectionConfig): string {
  if (cfg.metricKey === EMPTY_METRIC_KEY) return 'Empty chart';
  if (cfg.focusType === 'system') {
    return SYSTEM_METRIC_LABEL[cfg.metricKey] ?? 'System chart';
  }
  const focus = FOCUS_TYPE_LABEL[cfg.focusType] ?? cfg.focusType;
  const scope = cfg.focusKeys.length === 1
    ? cfg.focusKeys[0]
    : cfg.focusKeys.length === 0 ? 'all' : `${cfg.focusKeys.length} selected`;
  return `${focus} · ${scope}`;
}

function defaultChartConfig(): ChartSectionConfig {
  return {
    id: Date.now(),
    focusType: 'system',
    focusKeys: [],
    groupBy: 'carrier',
    busFilter: [],
    carrierFilter: [],
    metricKey: EMPTY_METRIC_KEY,
    chartType: 'line',
    timeframe: 'hourly',
    startIndex: 0,
    endIndex: 0,
    stacked: false,
  };
}

function defaultPivotConfig(): PivotChartConfig {
  return {
    id: Date.now(),
    sheet: 'generators',
    valueAttribute: '',
    groupBy: ['carrier'],
    filters: [],
    aggregate: 'sum',
    chartType: 'area',
    timeframe: 'hourly',
    stacked: true,
    startIndex: 0,
    endIndex: 100000,
  };
}

function newPivotCard(): Card { return { id: newId('pivot'), kind: 'pivot', config: defaultPivotConfig() }; }
function newChartCard(): Card { return { id: newId('chart'), kind: 'chart', config: defaultChartConfig() }; }
function newMapCard(): Card   { return { id: newId('map'),   kind: 'map' }; }
function newNotesCard(): Card { return { id: newId('notes'), kind: 'notes' }; }
function newCo2ShadowCard(): Card { return { id: newId('co2-shadow'), kind: 'co2-shadow' }; }
function newLoadAnalysisCard(): Card { return { id: newId('load-analysis'), kind: 'load-analysis' }; }

/** Kinds offered from an empty placeholder cell's "+" menu. The Pivot chart is
 *  the primary chart builder; the legacy metric chart stays available. */
const ADDABLE_CARDS = [
  { kind: 'pivot', label: 'Pivot chart' },
  { kind: 'chart', label: 'Metric chart' },
  { kind: 'map',   label: 'Map' },
  { kind: 'notes', label: 'Run notes' },
  { kind: 'co2-shadow', label: 'CO₂ shadow price' },
  { kind: 'load-analysis', label: 'Load analysis' },
  { kind: 'maintenance', label: 'Maintenance schedule' },
  { kind: 'phase-shifters', label: 'Phase shifters' },
  { kind: 'setpoint-duals', label: 'Ramp / set-point duals' },
];

function createCard(kind: string): Card {
  switch (kind) {
    case 'chart': return newChartCard();
    case 'map':   return newMapCard();
    case 'notes': return newNotesCard();
    case 'co2-shadow': return newCo2ShadowCard();
    case 'load-analysis': return newLoadAnalysisCard();
    case 'maintenance': return { id: newId('maintenance'), kind: 'maintenance' };
    case 'phase-shifters': return { id: newId('phase-shifters'), kind: 'phase-shifters' };
    case 'setpoint-duals': return { id: newId('setpoint-duals'), kind: 'setpoint-duals' };
    default:      return newPivotCard();
  }
}

/** Card kinds that show a total over result rows (served by `analysis/totals`). */
const TOTALS_CARDS: ReadonlySet<string> = new Set([
  'merit-order', 'company-breakdown', 'company-finance', 'company-statement', 'maintenance', 'emissions-breakdown',
  'capacity-expansion', 'stochastic-scenarios',
]);

interface Props {
  results: RunResults;
  model: WorkbookModel;
  bounds: LatLngBoundsExpression | null;
  busIndex: Record<string, GridRow>;
  /** System-aggregated time series — passed in from the parent because
   *  `useShownRun` already computes them once. Saves recomputing here. */
  dispatchRows?: TimeSeriesRow[];
  dispatchSeries?: TimeSeriesSeries[];
  storageRows?: TimeSeriesRow[];
  currencySymbol: string;
  analyticsFocus: AnalyticsFocus;
  onFocusChange: (focus: AnalyticsFocus) => void;
  /** localStorage key for this dashboard instance. */
  /** `null` disables layout persistence (always rebuild from initialLayout). */
  storageKey?: string | null;
  /** Initial layout if nothing is stored yet. */
  initialLayout?: DashboardLayout;
  /** `initialLayout` is made for the opened run (see `useDashboardLayout`). */
  followRun?: boolean;
  /** Show the Presets ▾ picker. Off for the curated Result tab. */
  showPresets?: boolean;
  /** Report, per output-series sheet, the MAX number of snapshots the current
   *  layout's per-asset charts need loaded (each chart's slider right edge), so
   *  the parent hydrates only those sheets at the length needed. Empty {} when
   *  the layout is system-only. */
  onNeedSeries?: (windows: Record<string, number>) => void;
  /** Report which per-asset detail kinds the layout's cards read from `results.assetDetails`
   *  (kind -> snapshots needed); the parent loads them from `GET /api/runs/{name}/assets`. */
  onNeedAssets?: (kinds: Partial<Record<AssetKind, number>>) => void;
  /** Stored-run name behind `results` (enables parametrised statistics queries). */
  runName?: string | null;
}

export function AnalyticsDashboard({
  results, model, bounds, busIndex,
  currencySymbol,
  analyticsFocus, onFocusChange,
  storageKey,
  initialLayout = DEFAULT_LAYOUT,
  followRun = false,
  showPresets = true,
  onNeedSeries,
  onNeedAssets,
  runName,
}: Props) {
  const experimentalOn = useExperimentalSwitch();
  const { layout, setLayout, editing, setEditing, resetToDefault } =
    useDashboardLayout(initialLayout, storageKey, followRun);
  const { alert: alertDialog } = useDialog();
  // The pathway investment period the displayed result is evaluated for (server payload).
  const selectedPeriod = results.pathway?.enabled ? results.pathway.selectedPeriod ?? null : null;

  // Tell the parent, per output-series sheet, the MAX snapshot count the layout's
  // pivot cards need loaded, so it hydrates only those sheets at that length. Runs
  // on layout change (card added / slider moved / preset loaded), not every render.
  // Per-asset CHARTS of a stored run are derived by the server (`/metrics`) and need
  // nothing hydrated; a layout without a pivot reports {} -> no fetch.
  useEffect(() => {
    if (!onNeedSeries) return;
    const totalSnaps = fullRunTimeline(results).length;
    const weight = results.runMeta?.snapshotWeight ?? 1;
    const windows: Record<string, number> = {};
    for (const card of layout.cards) {
      if (card.kind === 'pivot') {
        // A pivot whose value is an output series needs that one sheet hydrated,
        // up to the chart's window right-edge. Static / input values need none.
        const sheet = pivotSeriesSheet(card.config.sheet, card.config.valueAttribute);
        if (!sheet) continue;
        const end = effectiveEndIndex('generator', card.config.endIndex, totalSnaps, weight);
        windows[sheet] = Math.max(windows[sheet] ?? 0, end + 1);
      }
    }
    onNeedSeries(windows);
  }, [layout, onNeedSeries, results]);
  // The map (nodal prices) reads per-bus detail records.
  useEffect(() => {
    if (!onNeedAssets) return;
    const needsBuses = layout.cards.some((c) => c.kind === 'map');
    onNeedAssets(needsBuses ? { buses: fullRunTimeline(results).length || 1 } : {});
  }, [layout, onNeedAssets, results]);
  const [openMenu, setOpenMenu] = useState<'presets' | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const presetsMenuRef = useRef<HTMLDivElement | null>(null);

  // Close the Presets menu when clicking anywhere outside it.
  useEffect(() => {
    if (openMenu !== 'presets') return;
    const onDown = (e: MouseEvent) => {
      if (presetsMenuRef.current && !presetsMenuRef.current.contains(e.target as Node)) {
        setOpenMenu(null);
      }
    };
    document.addEventListener('mousedown', onDown);
    return () => document.removeEventListener('mousedown', onDown);
  }, [openMenu]);

  // Track which preset is currently in play so Reset re-imports *that*
  // preset rather than the hardcoded default. null = the initial layout.
  const [currentPresetKey, setCurrentPresetKey] = useState<string | null>(null);

  // Edit-mode staging: snapshot the layout when the user starts editing so
  // Cancel can revert every drag/resize/add. Apply just keeps the changes.
  const [editSnapshot, setEditSnapshot] = useState<DashboardLayout | null>(null);

  const startEditing = () => { setEditSnapshot(layout); setEditing(true); };
  const applyEditing = () => { setEditSnapshot(null); setEditing(false); setOpenMenu(null); };
  const cancelEditing = () => {
    if (editSnapshot) setLayout(editSnapshot);
    setEditSnapshot(null);
    setEditing(false);
    setOpenMenu(null);
  };

  const updateCard = (cardId: string, patch: Partial<Card>) =>
    setLayout({
      ...layout,
      cards: layout.cards.map((c) => (c.id === cardId ? ({ ...c, ...patch } as Card) : c)),
    });

  const updateChartConfig = (cardId: string, next: ChartSectionConfig) =>
    setLayout({
      ...layout,
      cards: layout.cards.map((c) =>
        c.id === cardId && c.kind === 'chart' ? { ...c, config: next } : c,
      ),
    });

  const updatePivotConfig = (cardId: string, next: PivotChartConfig) =>
    setLayout({
      ...layout,
      cards: layout.cards.map((c) =>
        c.id === cardId && c.kind === 'pivot' ? { ...c, config: next } : c,
      ),
    });

  // Save the current layout as a downloadable .json file the user can keep
  // on disk and re-import later (or share). The active layout still
  // autosaves to localStorage; this is the portable, explicit export.
  const handleExport = () => {
    const json = JSON.stringify(layout, null, 2);
    const blob = new Blob([json], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `ragnarok-dashboard-${new Date().toISOString().slice(0, 10)}.json`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
    setOpenMenu(null);
  };

  const handleImportFile = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = ''; // reset so the same file can be re-imported
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => {
      try {
        const parsed = JSON.parse(String(reader.result)) as DashboardLayout;
        if (parsed && Array.isArray(parsed.rows) && Array.isArray(parsed.cards)) {
          setLayout(parsed);
        } else {
          void alertDialog('That file is not a valid dashboard layout.', { title: 'Import failed' });
        }
      } catch {
        void alertDialog('Could not read that file as JSON.', { title: 'Import failed' });
      }
    };
    reader.readAsText(file);
  };

  const handleLoadPreset = (key: string) => {
    const preset = PRESETS.find((p) => p.key === key);
    if (preset) { setLayout(preset.build()); setCurrentPresetKey(key); }
    setOpenMenu(null);
  };

  // Reset re-imports the currently selected preset (a fresh copy, discarding
  // edits). If no preset has been picked, fall back to the initial layout.
  const handleReset = () => {
    const preset = currentPresetKey ? PRESETS.find((p) => p.key === currentPresetKey) : null;
    if (preset) setLayout(preset.build());
    else resetToDefault();
    setOpenMenu(null);
  };

  // Sums over result rows (expansion, emissions, companies, merit order, stochastic expectation,
  // maintenance hours) are server values: one request serves every card that shows a total.
  const needsTotals = layout.cards.some((c) => TOTALS_CARDS.has(c.kind));
  const totals = useAsync(
    runName && needsTotals ? `${runName}|totals|${selectedPeriod ?? ''}` : null,
    () => fetchRunAnalysis(runName as string, 'totals', { period: selectedPeriod }),
  );

  const renderCard = (card: Card): React.ReactNode => {
    try {
      switch (card.kind) {
        case 'chart':
          return (
            <UserDefinedChartCard
              compact
              section={card.config}
              results={results}
              model={model}
              currencySymbol={currencySymbol}
              onChange={(next) => updateChartConfig(card.id, next)}
              onClean={() => updateChartConfig(card.id, defaultChartConfig())}
              onRemove={() => { /* dashboard cell × handles removal */ }}
              title={card.title}
              onTitleChange={(next) => updateCard(card.id, { title: next.trim() || undefined })}
              runName={runName}
            />
          );
        case 'pivot':
          return (
            <PivotChartCard
              compact
              config={card.config}
              results={results}
              model={model}
              onChange={(next) => updatePivotConfig(card.id, next)}
              onClean={() => updatePivotConfig(card.id, defaultPivotConfig())}
              title={card.title}
              onTitleChange={(next) => updateCard(card.id, { title: next.trim() || undefined })}
            />
          );
        case 'map':
          return (
            <AnalyticsMapCard
              results={results}
              model={model}
              bounds={bounds}
              busIndex={busIndex}
              analyticsFocus={analyticsFocus}
              onFocusChange={onFocusChange}
              currencySymbol={currencySymbol}
              runName={runName}
            />
          );
        case 'notes':
          return (
            <ul className="dashboard-notes">
              {results.narrative.length === 0 && <li className="dashboard-notes-empty">No notes from this run.</li>}
              {results.narrative.map((item, i) => <li key={`${i}-${item}`}>{item}</li>)}
            </ul>
          );
        case 'kpi-strip':
          return <KpiStripCard currencySymbol={currencySymbol} runName={runName} period={selectedPeriod} />;
        case 'duration-curve':
          return runName
            ? <ServerDurationCurveCard runName={runName} source={card.source} currencySymbol={currencySymbol} period={selectedPeriod} />
            : <p className="dashboard-cell-missing">The duration curve needs a stored run.</p>;
        case 'merit-order':
          return (
            <MeritOrderCard
              entries={results.meritOrder ?? []}
              systemLoad={totals.data?.meritOrder?.systemPeakLoadMw ?? undefined}
              totalMw={totals.data?.meritOrder?.totalMw ?? null}
              marginalCostRange={totals.data?.meritOrder
                ? { min: totals.data.meritOrder.minMarginalCost, max: totals.data.meritOrder.maxMarginalCost }
                : null}
              currencySymbol={currencySymbol}
            />
          );
        case 'co2-shadow':
          return (
            <Co2ShadowCard
              currencySymbol={currencySymbol}
              shadow={results.co2Shadow ?? {
                found: false,
                constraint_name: null,
                shadow_price: 0,
                explicit_price: 0,
                cap_ktco2: null,
                status: 'none',
                note: 'No CO₂ shadow price for this run.',
              }}
            />
          );
        case 'generator-economics':
          return results.generatorEconomics
            ? <GeneratorEconomicsCard data={results.generatorEconomics} currencySymbol={currencySymbol} />
            : <p className="dashboard-cell-missing">No asset economics available for this run.</p>;
        case 'statistics':
          return results.statistics
            ? <StatisticsCard data={results.statistics} runName={runName ?? null} instanceId={card.id} />
            : <p className="dashboard-cell-missing">No statistics available for this run.</p>;
        case 'near-optimal':
          return results.nearOptimal
            ? <NearOptimalCard data={results.nearOptimal} />
            : <p className="dashboard-cell-missing">This run did not include MGA near-optimal exploration.</p>;
        case 'merchant':
          return results.merchant
            ? <MerchantCard data={results.merchant} />
            : <p className="dashboard-cell-missing">This run did not include merchant (price-taker) analysis.</p>;
        case 'company-breakdown':
          return results.companies
            ? <CompanyBreakdownCard data={results.companies} systemEmissionsTonnes={totals.data?.companies?.systemEmissionsTonnes ?? null} />
            : <p className="dashboard-cell-missing">No owner-tagged assets in this run.</p>;
        case 'company-finance':
          return results.companyFinance
            ? <CompanyFinanceCard data={results.companyFinance} totalNpv={totals.data?.companies?.totalNpv ?? null} />
            : <p className="dashboard-cell-missing">No company finance for this run (needs owner tags and an LP run).</p>;
        case 'company-statement':
          return results.companyStatement
            ? <CompanyStatementCard data={results.companyStatement} systemEmissionsTonnes={totals.data?.statement?.systemEmissionsTonnes ?? null} />
            : <p className="dashboard-cell-missing">No company P&amp;L for this run (needs owner tags and an LP run).</p>;
        case 'company-comparison':
          return (results.companies || results.companyFinance || results.companyStatement)
            ? <CompanyComparisonCard runName={runName} period={selectedPeriod} instanceId={card.id} />
            : <p className="dashboard-cell-missing">No owner-tagged companies to compare.</p>;
        case 'transition-risk':
          return results.companyStatement
            ? <TransitionRiskCard data={results.companyStatement} runName={runName} period={selectedPeriod} instanceId={card.id} />
            : <p className="dashboard-cell-missing">No company P&amp;L for this run (needs owner tags and an LP run).</p>;
        case 'adequacy':
          return results.adequacy
            ? <AdequacyCard data={results.adequacy} />
            : <p className="dashboard-cell-missing">No adequacy study (needs renewable generators with time-varying availability).</p>;
        case 'raw-sheets':
          return results.rawSheets && Object.keys(results.rawSheets).length > 0
            ? <RawSheetsCard data={results.rawSheets} />
            : <p className="dashboard-cell-missing">No unrecognised sheets in this import.</p>;
        case 'price-formation':
          return results.priceFormation
            ? <PriceFormationCard data={results.priceFormation} />
            : <p className="dashboard-cell-missing">No price-formation data for this run (needs an LP run with prices).</p>;
        case 'commitment':
          return results.commitment
            ? <CommitmentCard data={results.commitment} />
            : <p className="dashboard-cell-missing">No committable units in this run.</p>;
        case 'piecewise':
          return results.piecewise
            ? <PiecewiseCard data={results.piecewise} currencySymbol={currencySymbol} />
            : <p className="dashboard-cell-missing">No piecewise curves in this run (add a &lt;component&gt;-&lt;attribute&gt;-pw sheet in Forge).</p>;
        case 'maintenance':
          return results.maintenance
            ? <MaintenanceCard data={results.maintenance} hoursInMaintenance={totals.data?.maintenance?.hoursInMaintenance ?? null} />
            : <p className="dashboard-cell-missing">No maintainable units in this run (set <code>maintainable</code> on a generator, link or process).</p>;
        case 'phase-shifters':
          return results.phaseShifters
            ? <PhaseShiftersCard data={results.phaseShifters} instanceId={card.id} />
            : <p className="dashboard-cell-missing">No optimised phase shifters in this run (set <code>phase_shift_min</code> &lt; <code>phase_shift_max</code> on a transformer).</p>;
        case 'setpoint-duals':
          return <SetpointDualsCard results={results} runName={runName} period={selectedPeriod} currencySymbol={currencySymbol} />;
        case 'bid-strategy':
          return results.bidStrategy
            ? <BidStrategyCard data={results.bidStrategy} />
            : <p className="dashboard-cell-missing">This run did not include bid-strategy simulation.</p>;
        case 'optimal-bid':
          return results.optimalBid
            ? <OptimalBidCard data={results.optimalBid} />
            : <p className="dashboard-cell-missing">This run did not include optimal-bid search.</p>;
        case 'asset-swap':
          return results.assetSwap
            ? <AssetSwapCard data={results.assetSwap} />
            : <p className="dashboard-cell-missing">This run did not include an asset-swap what-if.</p>;
        case 'ess-business-case':
          return results.essBusinessCase
            ? <EssCard data={results.essBusinessCase} />
            : <p className="dashboard-cell-missing">This run did not include an ESS business case.</p>;
        case 'ppa':
          return results.ppa
            ? <PpaCard data={results.ppa} />
            : <p className="dashboard-cell-missing">This run did not include a PPA valuation.</p>;
        case 'energy-balance':
          return results.energyBalance
            ? <EnergyBalanceCard data={results.energyBalance} />
            : <p className="dashboard-cell-missing">This run is single-carrier — no sector-coupling balance.</p>;
        case 'demand-response':
          return results.demandResponse
            ? <DemandResponseCard data={results.demandResponse} />
            : <p className="dashboard-cell-missing">This run did not include demand response.</p>;
        case 'price-elastic':
          return results.priceElastic
            ? <PriceElasticCard data={results.priceElastic} />
            : <p className="dashboard-cell-missing">This run did not include price-elastic demand.</p>;
        case 'flex-demand':
          return results.flexDemand
            ? <FlexDemandCard data={results.flexDemand} currencySymbol={currencySymbol} />
            : <p className="dashboard-cell-missing">This run had no flexible demand resources.</p>;
        case 'ev-fleets':
          return results.evFleets
            ? <EvFleetsCard data={results.evFleets} />
            : <p className="dashboard-cell-missing">This run did not include an EV fleet.</p>;
        case 'power-flow':
          return results.powerFlow
            ? <PowerFlowCard data={results.powerFlow} />
            : <p className="dashboard-cell-missing">This run was not a power-flow study.</p>;
        case 'market-simulation':
          return results.marketSimulation
            ? <MarketSimulationCard data={results.marketSimulation} />
            : <p className="dashboard-cell-missing">This run was not a market simulation.</p>;
        case 'market-participants':
          return results.marketSimulation
            ? <MarketParticipantsCard data={results.marketSimulation} />
            : <p className="dashboard-cell-missing">This run was not a market simulation.</p>;
        case 'auction-book':
          return results.marketSimulation
            ? <AuctionBookCard data={results.marketSimulation} />
            : <p className="dashboard-cell-missing">This run was not a market simulation.</p>;
        case 'strategic-bidding':
          return results.strategicBidding
            ? <StrategicBiddingCard data={results.strategicBidding} />
            : <p className="dashboard-cell-missing">No strategic-bidding analysis in this run.</p>;
        case 'contingency':
          return results.contingency
            ? <ContingencyCard data={results.contingency} />
            : <p className="dashboard-cell-missing">This run was not an N-1 contingency analysis.</p>;
        case 'day-ahead':
          return results.dayAhead
            ? <DayAheadCard data={results.dayAhead} currencySymbol={currencySymbol} />
            : <p className="dashboard-cell-missing">This run had no separate day-ahead and real-time stages.</p>;
        case 'retirement':
          return results.retirement
            ? <RetirementCard data={results.retirement} currencySymbol={currencySymbol} />
            : <p className="dashboard-cell-missing">No unit could retire in this run.</p>;
        case 'capacity-market':
          return results.capacityMarket
            ? <CapacityMarketCard data={results.capacityMarket} currencySymbol={currencySymbol} />
            : <p className="dashboard-cell-missing">This run had no capacity market.</p>;
        case 'reserve':
          return results.reserve?.enabled
            ? <ReserveCard data={results.reserve} currencySymbol={currencySymbol} />
            : <p className="dashboard-cell-missing">This run did not co-optimize operating reserve.</p>;
        case 'outage-mc':
          return results.outageMc?.enabled
            ? <OutageMcCard data={results.outageMc} />
            : <p className="dashboard-cell-missing">This run was not a thermal forced-outage Monte Carlo study.</p>;
        case 'correlated-sampling':
          return results.correlatedSampling?.enabled
            ? <CorrelatedSamplingCard data={results.correlatedSampling} />
            : <p className="dashboard-cell-missing">This run was not a correlated multi-driver Monte Carlo study.</p>;
        case 'ramp':
          return results.ramp?.enabled
            ? <RampCard data={results.ramp} />
            : <p className="dashboard-cell-missing">This run did not enforce ramp-rate limits.</p>;
        case 'elcc':
          return results.elcc?.enabled
            ? <ElccCard data={results.elcc} />
            : <p className="dashboard-cell-missing">This run was not an ELCC / capacity-credit study.</p>;
        case 'convergence':
          return results.convergenceSampling?.enabled
            ? <ConvergenceCard data={results.convergenceSampling} />
            : <p className="dashboard-cell-missing">This run was not a convergence-controlled sampling study.</p>;
        case 'lmp-decomposition':
          return results.lmpDecomposition?.enabled
            ? <LmpDecompositionCard data={results.lmpDecomposition} />
            : <p className="dashboard-cell-missing">LMP decomposition was not enabled for this run.</p>;
        case 'emissions-breakdown':
          return results.emissionsBreakdown
            ? <EmissionsBreakdownCard data={results.emissionsBreakdown} totals={totals.data?.emissions ?? null} instanceId={card.id} />
            : <p className="dashboard-cell-missing">No emissions breakdown available.</p>;
        case 'auction':
          return results.marketSimulation
            ? <AuctionCard data={results.marketSimulation} />
            : <p className="dashboard-cell-missing">This run is not a market simulation (Market &amp; Policy, Market simulation).</p>;
        case 'procurement':
          return results.procurement
            ? <ProcurementCard data={results.procurement} currencySymbol={currencySymbol} />
            : <p className="dashboard-cell-missing">This run did not solve a site (Market, Procurement).</p>;
        case 'fuelContracts':
          return results.fuelContracts
            ? <FuelContractsCard data={results.fuelContracts} currencySymbol={currencySymbol} />
            : <p className="dashboard-cell-missing">This run has no fuel contracts (Market &amp; Policy, Fuel contracts).</p>;
        case 'pollutants':
          return results.pollutants
            ? <PollutantsCard data={results.pollutants} currencySymbol={currencySymbol} instanceId={card.id} />
            : <p className="dashboard-cell-missing">This run has no pollutant rules (Market &amp; Policy, SOx, NOx and dust).</p>;
        case 'capacity-expansion':
          return results.expansionResults && results.expansionResults.length > 0
            ? <CapacityExpansionCard assets={results.expansionResults} currencySymbol={currencySymbol} totals={totals.data?.expansion ?? null} />
            : <p className="dashboard-cell-missing">No capacity expansion in this run.</p>;
        case 'capacity-by-period':
          return results.pathway?.enabled
            ? <CapacityByPeriodCard model={model} results={results} instanceId={card.id} />
            : <p className="dashboard-cell-missing">Pathway not enabled.</p>;
        case 'pathway-overview':
          return results.pathway?.enabled
            ? <PathwayOverviewCard results={results} runName={runName} currencySymbol={currencySymbol} />
            : <p className="dashboard-cell-missing">Pathway not enabled.</p>;
        case 'annual-budgets':
          return <AnnualBudgetsCard runName={runName} />;
        case 'composites':
          return <CompositesCard runName={runName} period={selectedPeriod} currencySymbol={currencySymbol} />;
        case 'cost-breakdown':
          return <CostBreakdownCard results={results} currencySymbol={currencySymbol} />;
        case 'carrier-analysis':
          return <CarrierAnalysisCard runName={runName} period={selectedPeriod} currencySymbol={currencySymbol} />;
        case 'load-analysis':
          return <LoadAnalysisCard runName={runName} period={selectedPeriod} currencySymbol={currencySymbol} />;
        case 'stochastic-scenarios':
          return results.stochastic?.enabled
            ? <StochasticScenariosCard stochastic={results.stochastic} currencySymbol={currencySymbol} expected={totals.data?.stochastic ?? null} />
            : <p className="dashboard-cell-missing">Stochastic mode not enabled.</p>;
      }
    } catch (err) {
      return <p className="dashboard-cell-missing">Card failed to render.</p>;
    }
    // A saved dashboard can hold a card that is gone, such as the comparison of PPA shapes.
    return <p className="dashboard-cell-missing">This card is no longer part of the app ({String((card as { kind: unknown }).kind)}). Remove it from the dashboard.</p>;
  };

  const cardTitle = (card: Card): string => {
    if (card.title) return card.title;
    if (card.kind === 'pivot') {
      const cfg = card.config;
      if (!cfg.valueAttribute) return 'Empty chart';
      const grp = cfg.groupBy.length ? ` by ${cfg.groupBy.join(' + ')}` : '';
      const tf = cfg.chartType !== 'donut' && cfg.timeframe && cfg.timeframe !== 'hourly' ? ` · ${cfg.timeframe}` : '';
      return `${cfg.sheet} · ${cfg.valueAttribute}${grp}${tf}`;
    }
    if (card.kind === 'chart') {
      const label = chartCardTitle(card.config);
      const tf = card.config.timeframe;
      // Donuts always show the full-period total, so the timeframe is irrelevant
      // (and misleading) in the title — omit it there.
      const tfSuffix = card.config.chartType === 'donut'
        ? ''
        : (tf && tf !== 'hourly' ? ` · ${tf}` : '');
      return `${label}${tfSuffix}`;
    }
    switch (card.kind) {
      case 'map': return 'Network map';
      case 'notes': return 'Run notes';
      case 'kpi-strip': return 'KPIs';
      case 'duration-curve': return card.source === 'price' ? 'Price duration curve' : 'Load duration curve';
      case 'merit-order': return 'Merit order (supply stack)';
      case 'co2-shadow': return 'CO₂ shadow price';
      case 'generator-economics': return 'Asset economics (revenue & recovery)';
      case 'statistics': return 'PyPSA statistics (per-carrier metrics)';
      case 'near-optimal': return 'Near-optimal capacity corridor (MGA)';
      case 'merchant': return 'Merchant economics (price-taker)';
      case 'company-breakdown': return 'Company breakdown (per-owner KPIs)';
      case 'company-finance': return 'Company finance (NPV / IRR / payback)';
      case 'company-statement': return 'Company P&L (per-owner annual statement)';
      case 'company-comparison': return 'Company comparison (rank owners side by side)';
      case 'transition-risk': return 'Transition risk (carbon-price margin erosion)';
      case 'adequacy': return 'Resource adequacy (LOLE / EENS)';
      case 'raw-sheets': return 'Imported raw sheets (unrecognised)';
      case 'price-formation': return 'Price formation (why the price is what it is)';
      case 'commitment': return 'Unit commitment (starts & on/off)';
      case 'piecewise': return 'Piecewise cost curves (solved)';
      case 'maintenance': return 'Maintenance schedule (maintainable units)';
      case 'phase-shifters': return 'Phase shifters (optimised angles)';
      case 'setpoint-duals': return 'Ramp and set-point duals (shadow prices)';
      case 'bid-strategy': return 'Bid strategy (markup vs price-taker)';
      case 'optimal-bid': return 'Optimal bid (profit-maximising markup)';
      case 'asset-swap': return 'Asset swap (repowering what-if)';
      case 'ess-business-case': return 'ESS business case (size sweep)';
      case 'ppa': return 'PPA contract (CfD settlement)';
      case 'energy-balance': return 'Energy balance (by carrier)';
      case 'demand-response': return 'Demand response (shiftable load)';
      case 'price-elastic': return 'Price-elastic demand';
      case 'flex-demand': return 'Flexible demand resources';
      case 'ev-fleets': return 'EV fleets (charging and vehicle-to-grid)';
      case 'power-flow': return 'Power flow (convergence & voltages)';
      case 'market-simulation': return 'Market simulation (prices & unit economics)';
      case 'market-participants': return 'Auction participants (per-owner profit)';
      case 'auction-book': return 'Auction book (bid stack & clearing)';
      case 'strategic-bidding': return 'Strategic bidding (market power best response)';
      case 'contingency': return 'N-1 contingency (security)';
      case 'day-ahead': return 'Day-ahead and real time';
      case 'retirement': return 'Economic retirement';
      case 'capacity-market': return 'Capacity market';
      case 'reserve': return 'Operating reserve (price & headroom)';
      case 'outage-mc': return 'Outage Monte Carlo (LOLE / EUE distribution)';
      case 'correlated-sampling': return 'Correlated sampling (weather-driven stress)';
      case 'ramp': return 'Ramp-rate limits (timestep-weighted)';
      case 'elcc': return 'ELCC / capacity credit';
      case 'convergence': return 'Convergence sampling (batched Monte Carlo + maintenance)';
      case 'lmp-decomposition': return 'LMP decomposition (energy vs congestion)';
      case 'emissions-breakdown': return 'Emissions by generator / carrier';
      case 'auction': return 'Auction: zones, blocks, settlement';
      case 'procurement': return 'Procurement of the site';
      case 'fuelContracts': return 'Fuel contracts and take-or-pay';
      case 'pollutants': return 'SOx, NOx, dust and CO2: emissions, cost, limits';
      case 'capacity-expansion': return 'Capacity expansion';
      case 'capacity-by-period': return 'Capacity by period';
      case 'pathway-overview': return 'Pathway: all periods';
      case 'annual-budgets': return 'Annual budgets (budget, achieved, dual)';
      case 'composites': return 'Composites (output, starts, BESS cycles, H2 share, LCOH)';
      case 'cost-breakdown': return 'Cost breakdown';
      case 'carrier-analysis': return 'Carrier performance';
      case 'load-analysis': return 'Load analysis';
      case 'stochastic-scenarios': return 'Stochastic scenarios';
    }
    return 'Card';
  };

  // Rename text input on the chart settings modal is rendered by
  // UserDefinedChartCard. The card object is passed through so a small
  // adapter handles the title field. Same for map's rename affordance —
  // simpler: a tiny inline rename overlay activated on cell title click.

  return (
    <div className="analytics-dashboard">
      <div className="dashboard-toolbar">
        {editing ? (
          <>
            <button className="tb-btn tb-btn--active" onClick={applyEditing}>Apply</button>
            <button className="tb-btn tb-btn--muted" onClick={cancelEditing}>Cancel</button>
          </>
        ) : (
          <button className="tb-btn" onClick={startEditing}>Edit layout</button>
        )}

        {showPresets && (
          <>
            <div className="dashboard-toolbar-sep" />
            <div className="dashboard-toolbar-menu" ref={presetsMenuRef}>
              <button
                className="tb-btn"
                // Stable hook for the Training walkthrough. The default layout
                // reports ONE system price, which on a networked model is an
                // average across buses — the Nodal view preset behind this menu
                // is the only place the per-bus prices appear.
                data-tour="dashboard-presets"
                onClick={() => setOpenMenu(openMenu === 'presets' ? null : 'presets')}
              >
                Presets ▾
              </button>
              {openMenu === 'presets' && (
                <div className="dashboard-toolbar-pop dashboard-toolbar-pop--wide">
                  {PRESETS.map((p) => (
                    <button
                      key={p.key}
                      className="dashboard-preset-row"
                      onClick={() => handleLoadPreset(p.key)}
                      title={p.description}
                    >
                      <span className="dashboard-preset-label">{p.label}</span>
                      <span className="dashboard-preset-desc">{p.description}</span>
                    </button>
                  ))}
                </div>
              )}
            </div>
          </>
        )}

        {editing && (
          <>
            <button className="tb-btn" onClick={handleExport} title="Download this layout as a .json file">
              Save layout…
            </button>
            <button className="tb-btn" onClick={() => fileInputRef.current?.click()} title="Import a layout from a .json file">
              Import…
            </button>
            <input
              ref={fileInputRef}
              type="file"
              accept="application/json,.json"
              style={{ display: 'none' }}
              onChange={handleImportFile}
            />
            <div className="dashboard-toolbar-sep" />
            <button className="tb-btn tb-btn--muted" onClick={handleReset} title="Re-import the current preset (discards edits)">
              Reset
            </button>
          </>
        )}
      </div>

      <Dashboard
        layout={layout}
        onLayoutChange={setLayout}
        editing={editing}
        renderCard={renderCard}
        cardTitle={cardTitle}
        onCardRename={(cardId, title) => updateCard(cardId, { title })}
        addableCards={experimentalOn ? ADDABLE_CARDS : ADDABLE_CARDS.filter((c) => c.kind !== 'maintenance')}
        createCard={createCard}
      />
    </div>
  );
}
