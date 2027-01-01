/**
 * Result sub-tab default preset — a curated dashboard built from the
 * card kinds the engine supports, conditional on what data exists in
 * the run results.
 *
 * Built lazily from `results` so each run gets a layout that omits
 * rows whose data is empty (no storage, no pathway, no stochastic,
 * etc.). Once the user saves a custom layout, this builder is no
 * longer consulted — the stored layout wins.
 */
import { RunResults, ChartSectionConfig, WorkbookModel } from 'app/types';
import { EMPTY_METRIC_KEY } from 'app/constants';
import { dualSheetsOf } from 'results/results/analytics/logic/dualViews';
import { Card, DashboardLayout, PivotChartConfig } from './types';

let _id = 0;
const id = (p: string) => `${p}-${Date.now().toString(36)}-${(_id++).toString(36)}`;

function chartConfig(patch: Partial<ChartSectionConfig>): ChartSectionConfig {
  return {
    id: Date.now() + Math.random(),
    focusType: 'system',
    focusKeys: [],
    groupBy: 'carrier',
    busFilter: [],
    carrierFilter: [],
    metricKey: EMPTY_METRIC_KEY,
    chartType: 'line',
    timeframe: 'hourly',
    startIndex: 0,
    endIndex: 100000,
    stacked: false,
    ...patch,
  };
}

interface RowInput {
  height?: number;
  autoHeight?: boolean;
  cards: Array<{ card: Card; flex?: number }>;
}

function row(input: RowInput) {
  return {
    row: {
      id: id('row'),
      height: input.height ?? 280,
      autoHeight: input.autoHeight ?? true,
      cells: input.cards.map((c) => ({ id: id('cell'), flex: c.flex ?? 1, cardId: c.card.id })),
    },
    cards: input.cards.map((c) => c.card),
  };
}

function makeChart(patch: Partial<ChartSectionConfig>): Card {
  return { id: id('chart'), kind: 'chart', config: chartConfig(patch) };
}

function pivotConfig(patch: Partial<PivotChartConfig>): PivotChartConfig {
  return {
    id: Date.now() + Math.random(),
    sheet: 'generators',
    valueAttribute: 'p',
    groupBy: ['carrier'],
    filters: [],
    aggregate: 'sum',
    chartType: 'area',
    timeframe: 'hourly',
    stacked: true,
    startIndex: 0,
    endIndex: 100000,
    ...patch,
  };
}

// The fully-configurable chart: any component, any column (static / temporal /
// input), multi group-by, multi filter, any chart type — unlike the metric
// chart, which is locked to a fixed metric registry.
function makePivot(patch: Partial<PivotChartConfig>): Card {
  return { id: id('pivot'), kind: 'pivot', config: pivotConfig(patch) };
}

export function buildResultPreset(results: RunResults, model?: WorkbookModel | null): DashboardLayout {
  // Network-analysis runs (power flow / N-1 contingency) carry no optimise data
  // (dispatch / cost / price), so the standard charts would be empty. Give them
  // a focused layout: KPIs + the study card + the map.
  if (results.powerFlow || results.contingency) {
    const studyCard: Card = results.powerFlow
      ? { id: id('pf'), kind: 'power-flow' }
      : { id: id('ctg'), kind: 'contingency' };
    const naRows = [
      row({ height: 90, autoHeight: false, cards: [{ card: { id: id('kpi'), kind: 'kpi-strip' } }] }),
      row({ cards: [{ card: studyCard }] }),
      row({ cards: [{ card: { id: id('map'), kind: 'map' } }] }),
      row({ cards: [{ card: { id: id('notes'), kind: 'notes' } }] }),
    ];
    return { rows: naRows.map((r) => r.row), cards: naRows.flatMap((r) => r.cards) };
  }

  // Market-simulation study (B2): rule-based clearing — no optimise economics,
  // but dispatch + system price ARE filled from the simulation, so show them
  // alongside the market card and the supply stack.
  if (results.marketSimulation) {
    const msRows = [
      row({ height: 90, autoHeight: false, cards: [{ card: { id: id('kpi'), kind: 'kpi-strip' } }] }),
      row({ cards: [{ card: makeChart({ metricKey: 'dispatch', chartType: 'area', stacked: true }) }] }),
      row({ cards: [
        { card: makeChart({ metricKey: 'system_price' }) },
        { card: { id: id('merit'), kind: 'merit-order' } as Card },
      ] }),
      row({ cards: [{ card: { id: id('marketsim'), kind: 'market-simulation' } as Card }] }),
      ...(results.marketSimulation.auction ? [row({ cards: [{ card: { id: id('auction'), kind: 'auction' } as Card }] })] : []),
      ...(results.reserve?.enabled ? [row({ cards: [{ card: { id: id('reserve'), kind: 'reserve' } as Card }] })] : []),
      row({ cards: [{ card: { id: id('auctionbook'), kind: 'auction-book' } as Card }] }),
      ...((results.marketSimulation.participants?.length ?? 0) > 0
        ? [row({ cards: [{ card: { id: id('parts'), kind: 'market-participants' } as Card }] })]
        : []),
      ...(results.strategicBidding
        ? [row({ cards: [{ card: { id: id('strategic'), kind: 'strategic-bidding' } as Card }] })]
        : []),
      row({ cards: [{ card: { id: id('notes'), kind: 'notes' } }] }),
    ];
    return { rows: msRows.map((r) => r.row), cards: msRows.flatMap((r) => r.cards) };
  }

  // Check storageUnits in assetDetails (live run) OR any non-zero value in the
  // pre-computed storageSeries (analytics-bundle view where series = null and
  // assetDetails is empty).
  const hasStorage =
    (results.assetDetails && Object.values(results.assetDetails.storageUnits || {}).length > 0) ||
    (results.storageSeries?.some((p) => p.charge > 0 || p.discharge > 0 || p.state > 0) ?? false);
  const hasPathway   = !!results.pathway?.enabled;
  const hasAnnualBudgets = !!(results.annualBudgets && results.annualBudgets.length > 0);
  const hasComposites = (model?.RAGNAROK_PLANTS?.length ?? 0) > 0;
  const hasCostBreakdown = (results.costBreakdown ?? []).some((l) => l.value !== 0);
  const hasExpansion = !!(results.expansionResults && results.expansionResults.length > 0);
  const hasStoch     = !!results.stochastic?.enabled;
  const hasEmissionsBd = !!(results.emissionsBreakdown && (
    results.emissionsBreakdown.byCarrier.length > 0 || results.emissionsBreakdown.byGenerator.length > 0
  ));
  const hasEconomics = !!(results.generatorEconomics && (
    results.generatorEconomics.generators.length > 0 || results.generatorEconomics.storage.length > 0
  ));
  const hasStatistics = !!(results.statistics && results.statistics.rows.length > 0);
  const hasNearOptimal = !!(results.nearOptimal && results.nearOptimal.alternatives.length > 0);
  const hasMerchant = !!(results.merchant && results.merchant.assets.length > 0);
  const hasCompanies = !!(results.companies && results.companies.companies.length > 0);
  const hasCompanyFinance = !!(results.companyFinance && results.companyFinance.companies.length > 0);
  const hasCompanyStatement = !!(results.companyStatement && results.companyStatement.companies.length > 0);
  const hasPriceFormation = !!(results.priceFormation && results.priceFormation.series.length > 0);
  const hasCommitment = !!(results.commitment && results.commitment.generators.length > 0);
  const hasBidStrategy = !!results.bidStrategy;
  const hasOptimalBid = !!(results.optimalBid && results.optimalBid.curve.length > 0);
  const hasAssetSwap = !!results.assetSwap;
  const hasEss = !!(results.essBusinessCase && results.essBusinessCase.sizes.length > 0);
  const hasPpa = !!(results.ppa && results.ppa.energyMWh > 0);
  const hasPpaExplorer = !!(results.ppaExplorer && results.ppaExplorer.shapes.length > 0);
  const hasEnergyBalance = !!(results.energyBalance && results.energyBalance.carriers.length > 0);
  const hasDemandResponse = !!(results.demandResponse && results.demandResponse.loads.length > 0);
  const hasPriceElastic = !!(results.priceElastic && results.priceElastic.loads.length > 0);
  const hasFlexDemand = !!results.flexDemand?.resources.length;
  const hasEvFleets = !!(results.evFleets && results.evFleets.fleets.length > 0);
  const hasReserve = !!results.reserve?.enabled;
  const hasOutageMc = !!results.outageMc?.enabled;
  const hasCorrelatedSampling = !!results.correlatedSampling?.enabled;
  const hasRamp = !!results.ramp?.enabled;
  const hasElcc = !!results.elcc?.enabled;
  const hasConvergence = !!results.convergenceSampling?.enabled;
  const hasLmpDecomposition = !!results.lmpDecomposition?.enabled;

  const rows: Array<ReturnType<typeof row>> = [];

  // 1. KPI strip — fixed pixel height, full width
  const kpi: Card = { id: id('kpi'), kind: 'kpi-strip' };
  rows.push(row({ height: 90, autoHeight: false, cards: [{ card: kpi }] }));

  // 2. Headline: generation dispatch by carrier — full-width time series
  rows.push(row({
    cards: [
      { card: makeChart({ metricKey: 'dispatch', chartType: 'area', stacked: true }) },
    ],
  }));

  // H2′ — unrecognised imported sheets, surfaced verbatim.
  if (results.rawSheets && Object.keys(results.rawSheets).length > 0) {
    rows.push(row({ cards: [{ card: { id: id('raw'), kind: 'raw-sheets' } as Card }] }));
  }

  // Piecewise-linear cost / efficiency curves (PyPSA 1.3+) — only when the model has any.
  if (results.piecewise) {
    rows.push(row({ cards: [{ card: { id: id('pw'), kind: 'piecewise' } as Card }] }));
  }

  // Scheduled maintenance (P11) and optimised phase shifters (P12) — only when present.
  if (results.maintenance && results.maintenance.units.length > 0) {
    rows.push(row({ cards: [{ card: { id: id('maint'), kind: 'maintenance' } as Card }] }));
  }
  if (results.phaseShifters && results.phaseShifters.transformers.length > 0) {
    rows.push(row({ cards: [{ card: { id: id('pst'), kind: 'phase-shifters' } as Card }] }));
  }
  // Ramp-limit / set-point duals (P30) — only when the solve produced any.
  if (dualSheetsOf(results).length > 0) {
    rows.push(row({ cards: [{ card: { id: id('duals'), kind: 'setpoint-duals' } as Card }] }));
  }

  // Resource adequacy (A1+A2) — when the run has a stochastic renewable ensemble.
  if (results.adequacy) {
    rows.push(row({ cards: [{ card: { id: id('adq'), kind: 'adequacy' } as Card }] }));
  }

  // 3. Demand + price + storage SoC by carrier, side by side. The SoC chart
  //    drops out automatically when the run has no storage.
  rows.push(row({
    cards: [
      { card: makeChart({ metricKey: 'load' }) },
      { card: makeChart({ metricKey: 'system_price' }) },
      ...(hasStorage ? [{ card: makeChart({ metricKey: 'storage_soc_by_carrier' }) }] : []),
    ],
  }));

  // 3b. Explore — a fully-configurable Pivot chart, front and centre. Unlike the
  //     curated metric charts above, this one plots ANY component and column
  //     (static / temporal / input), with multi group-by, multi filter and any
  //     chart type. Two starters: dispatch over time, and capacity by carrier.
  rows.push(row({
    cards: [
      { card: makePivot({ valueAttribute: 'p', chartType: 'area', stacked: true }) },
      { card: makePivot({ valueAttribute: 'p_nom_opt', chartType: 'grouped-bar', stacked: false, timeframe: 'aggregated' }) },
    ],
  }));

  // 3. Energy mix donut + cost donut (donuts via chart card)
  rows.push(row({
    cards: [
      { card: makeChart({ metricKey: 'dispatch', chartType: 'donut' }) },
      { card: makeChart({ metricKey: 'dispatch_by_gen', chartType: 'donut' }) },
    ],
  }));

  // 4. Duration curves
  const loadDur:  Card = { id: id('dur-load'),  kind: 'duration-curve', source: 'load' };
  const priceDur: Card = { id: id('dur-price'), kind: 'duration-curve', source: 'price' };
  rows.push(row({ cards: [{ card: loadDur }, { card: priceDur }] }));

  // 4b. Price formation — why the price is what it is (conditional on prices)
  if (hasPriceFormation) {
    const pf: Card = { id: id('pf'), kind: 'price-formation' };
    rows.push(row({ cards: [{ card: pf }] }));
  }

  // 4c. Unit commitment — starts & on/off patterns (conditional on committable)
  if (hasCommitment) {
    const cm: Card = { id: id('commit'), kind: 'commitment' };
    rows.push(row({ cards: [{ card: cm }] }));
  }

  // 5. Merit order + curtailment-by-carrier line chart. The curtailment chart
  // takes the slot the CO₂-shadow card used to occupy; the carrier-analysis
  // table below is now full-width. (The co2-shadow card kind still exists and
  // can be added from an empty cell's "+" menu — only the default layout drops it.)
  const merit:  Card = { id: id('merit'),    kind: 'merit-order' };
  const curt = makeChart({ metricKey: 'curtailment', chartType: 'line' });
  rows.push(row({ cards: [{ card: merit }, { card: curt }] }));

  // 6. Emissions breakdown (conditional)
  if (hasEmissionsBd) {
    const eb: Card = { id: id('em-bd'), kind: 'emissions-breakdown' };
    rows.push(row({ cards: [{ card: eb }] }));
  }

  // 6a. The plan and bill of a site (conditional on a run of procurement)
  if (results.procurement) {
    const plan: Card = { id: id('procurement'), kind: 'procurement' };
    rows.push(row({ cards: [{ card: plan }] }));
  }

  // 6a. Fuel contracts (conditional on contracts in the model)
  if (results.fuelContracts) {
    const con: Card = { id: id('fuelContracts'), kind: 'fuelContracts' };
    rows.push(row({ cards: [{ card: con }] }));
  }

  // 6a. Pollutants other than CO2 (conditional on rules in the model)
  if (results.pollutants) {
    const pol: Card = { id: id('pollutants'), kind: 'pollutants' };
    rows.push(row({ cards: [{ card: pol }] }));
  }

  // 6a. Day-ahead and real time (conditional)
  if (results.dayAhead) {
    rows.push(row({ cards: [{ card: { id: id('day-ahead'), kind: 'day-ahead' } }] }));
  }

  // 6a. What retires and the capacity market (conditional)
  if (results.retirement) {
    rows.push(row({ cards: [{ card: { id: id('retirement'), kind: 'retirement' } }] }));
  }
  if (results.capacityMarket) {
    rows.push(row({ cards: [{ card: { id: id('capacity-market'), kind: 'capacity-market' } }] }));
  }

  // 6b. Operating reserve co-optimization (conditional)
  if (hasReserve) {
    const rsv: Card = { id: id('reserve'), kind: 'reserve' };
    rows.push(row({ cards: [{ card: rsv }] }));
  }

  // 6c. Thermal forced-outage Monte Carlo reliability (conditional)
  if (hasOutageMc) {
    const omc: Card = { id: id('outage-mc'), kind: 'outage-mc' };
    rows.push(row({ cards: [{ card: omc }] }));
  }

  // 6c′. Correlated multi-driver Monte Carlo reliability (conditional)
  if (hasCorrelatedSampling) {
    const csm: Card = { id: id('correlated-sampling'), kind: 'correlated-sampling' };
    rows.push(row({ cards: [{ card: csm }] }));
  }

  // 6d. Timestep-weighted ramp-rate limits (conditional)
  if (hasRamp) {
    const rmp: Card = { id: id('ramp'), kind: 'ramp' };
    rows.push(row({ cards: [{ card: rmp }] }));
  }

  // 6e. ELCC / capacity credit (conditional)
  if (hasElcc) {
    const elc: Card = { id: id('elcc'), kind: 'elcc' };
    rows.push(row({ cards: [{ card: elc }] }));
  }

  // 6f. Convergence-controlled sampling + maintenance placement (conditional)
  if (hasConvergence) {
    const cvg: Card = { id: id('convergence'), kind: 'convergence' };
    rows.push(row({ cards: [{ card: cvg }] }));
  }

  // 6g. LMP decomposition — energy vs congestion (conditional)
  if (hasLmpDecomposition) {
    const lmp: Card = { id: id('lmp-decomposition'), kind: 'lmp-decomposition' };
    rows.push(row({ cards: [{ card: lmp }] }));
  }

  // (Storage SoC lives in the demand · price · SoC row above.)

  // 8. Capacity by period (conditional on pathway)
  if (hasPathway) {
    const cbp: Card = { id: id('cbp'), kind: 'capacity-by-period' };
    rows.push(row({ cards: [{ card: cbp }] }));
    // 8b. The whole pathway across its periods: capacity, generation, cost, emissions per period and in total.
    const po: Card = { id: id('po'), kind: 'pathway-overview' };
    rows.push(row({ height: 210, cards: [{ card: po }] }));
  }

  // 8c. Annual budgets against what the solve achieved (conditional on the module having written any).
  if (hasAnnualBudgets) {
    const ab: Card = { id: id('ab'), kind: 'annual-budgets' };
    rows.push(row({ height: 200, cards: [{ card: ab }] }));
  }

  // 8d. Composite assets (BESS, CCGT / OCGT, co-firing, P2X): the model has plant registry rows.
  if (hasComposites) {
    const cp: Card = { id: id('cp'), kind: 'composites' };
    // Sized to its table (header + one line per composite + the note), not to the dashboard's width-based default.
    rows.push(row({ height: Math.min(560, 130 + 34 * (model?.RAGNAROK_PLANTS?.length ?? 1)), autoHeight: false, cards: [{ card: cp }] }));
  }

  // 8e. Where the objective went, line by line (capital, operating, fuel, start-up tiers ...).
  if (hasCostBreakdown) {
    const cb: Card = { id: id('cb'), kind: 'cost-breakdown' };
    const lineCount = (results.costBreakdown ?? []).filter((l) => l.value !== 0).length;
    rows.push(row({ height: Math.min(560, 90 + 30 * (lineCount + 1)), autoHeight: false, cards: [{ card: cb }] }));
  }

  // 9. Capacity expansion (conditional)
  if (hasExpansion) {
    const ce: Card = { id: id('ce'), kind: 'capacity-expansion' };
    rows.push(row({ cards: [{ card: ce }] }));
  }

  // 9b. Asset economics — revenue / margin / capex recovery (F0, conditional)
  if (hasEconomics) {
    const econ: Card = { id: id('econ'), kind: 'generator-economics' };
    rows.push(row({ cards: [{ card: econ }] }));
  }

  // 9c. PyPSA statistics — canonical per-carrier metrics table (conditional)
  if (hasStatistics) {
    const stats: Card = { id: id('stats'), kind: 'statistics' };
    rows.push(row({ cards: [{ card: stats }] }));
  }

  // 9d. MGA near-optimal capacity corridor (conditional)
  if (hasNearOptimal) {
    const mga: Card = { id: id('mga'), kind: 'near-optimal' };
    rows.push(row({ cards: [{ card: mga }] }));
  }

  // 9e. Merchant / price-taker owner economics (conditional)
  if (hasMerchant) {
    const merch: Card = { id: id('merch'), kind: 'merchant' };
    rows.push(row({ cards: [{ card: merch }] }));
  }

  // 9e2. Bid-strategy simulation — markup vs price-taker baseline (conditional)
  if (hasBidStrategy) {
    const bid: Card = { id: id('bid'), kind: 'bid-strategy' };
    rows.push(row({ cards: [{ card: bid }] }));
  }

  // 9e3. Optimal-bid finder — profit-maximising markup sweep (conditional)
  if (hasOptimalBid) {
    const ob: Card = { id: id('optbid'), kind: 'optimal-bid' };
    rows.push(row({ cards: [{ card: ob }] }));
  }

  // 9e4. Asset-swap / repowering what-if — before vs after delta (conditional)
  if (hasAssetSwap) {
    const sw: Card = { id: id('swap'), kind: 'asset-swap' };
    rows.push(row({ cards: [{ card: sw }] }));
  }

  // 9e5. ESS business case — battery size sweep (conditional)
  if (hasEss) {
    const ess: Card = { id: id('ess'), kind: 'ess-business-case' };
    rows.push(row({ cards: [{ card: ess }] }));
  }

  // 9e6. PPA contract — CfD settlement vs spot (conditional)
  if (hasPpa) {
    const ppa: Card = { id: id('ppa'), kind: 'ppa' };
    rows.push(row({ cards: [{ card: ppa }] }));
  }

  // 9e6b. PPA opportunity explorer — shape ranking (DW4, conditional)
  if (hasPpaExplorer) {
    const pe: Card = { id: id('ppa-explorer'), kind: 'ppa-explorer' };
    rows.push(row({ cards: [{ card: pe }] }));
  }

  // 9e7. Per-carrier energy balance — sector coupling (conditional; multi-carrier)
  if (hasEnergyBalance) {
    const eb: Card = { id: id('energy-balance'), kind: 'energy-balance' };
    rows.push(row({ cards: [{ card: eb }] }));
  }

  // 9e8. Demand response — shiftable-load outcome (conditional)
  if (hasDemandResponse) {
    const dr: Card = { id: id('demand-response'), kind: 'demand-response' };
    rows.push(row({ cards: [{ card: dr }] }));
  }

  // 9e9. Price-elastic demand — voluntary reduction vs WTP (conditional)
  if (hasPriceElastic) {
    const pe: Card = { id: id('price-elastic'), kind: 'price-elastic' };
    rows.push(row({ cards: [{ card: pe }] }));
  }

  // Flexible demand resources of the project (conditional)
  if (hasFlexDemand) {
    const flex: Card = { id: id('flex-demand'), kind: 'flex-demand' };
    rows.push(row({ cards: [{ card: flex }] }));
  }

  // 9e10. EV fleets: charging, vehicle-to-grid and driving energy (conditional)
  if (hasEvFleets) {
    const evf: Card = { id: id('ev-fleets'), kind: 'ev-fleets' };
    rows.push(row({ cards: [{ card: evf }] }));
  }

  // 9f. Company / owner dimension — per-company KPIs (F1, conditional)
  if (hasCompanies) {
    const co: Card = { id: id('co'), kind: 'company-breakdown' };
    rows.push(row({ cards: [{ card: co }] }));
  }

  // 9g. Company-level financial model — NPV/IRR/payback/DSCR (F2, conditional)
  if (hasCompanyFinance) {
    const fin: Card = { id: id('fin'), kind: 'company-finance' };
    rows.push(row({ cards: [{ card: fin }] }));
  }

  // 9h. Consolidated per-company P&L statement (conditional).
  if (hasCompanyStatement) {
    const st: Card = { id: id('stmt'), kind: 'company-statement' };
    rows.push(row({ cards: [{ card: st }] }));
  }

  // 9i. Cross-company comparison — available whenever any per-company block is.
  if (hasCompanies || hasCompanyFinance || hasCompanyStatement) {
    const cmp: Card = { id: id('cmp'), kind: 'company-comparison' };
    rows.push(row({ cards: [{ card: cmp }] }));
  }

  // 9j. Transition risk — carbon-price margin erosion (needs the P&L statement).
  if (hasCompanyStatement) {
    const tr: Card = { id: id('tr'), kind: 'transition-risk' };
    rows.push(row({ cards: [{ card: tr }] }));
  }

  // 10. Carrier analysis — full-width performance table.
  const ca: Card = { id: id('ca'), kind: 'carrier-analysis' };
  rows.push(row({ cards: [{ card: ca }] }));

  // 11. Stochastic scenarios (conditional)
  if (hasStoch) {
    const ss: Card = { id: id('ss'), kind: 'stochastic-scenarios' };
    rows.push(row({ cards: [{ card: ss }] }));
  }

  // 12. Notes
  const notes: Card = { id: id('notes'), kind: 'notes' };
  rows.push(row({ cards: [{ card: notes }] }));

  return {
    rows: rows.map((r) => r.row),
    cards: rows.flatMap((r) => r.cards),
  };
}
