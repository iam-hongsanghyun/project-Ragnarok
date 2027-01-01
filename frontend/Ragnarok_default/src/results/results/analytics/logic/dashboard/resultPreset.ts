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
import { resultCards, type ResultLayout } from 'app/runs/resultCards';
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

type Row = ReturnType<typeof row>;
interface PlacedRow { order: number; row: Row }

const KPIS = { order: 10, row: () => row({ height: 90, autoHeight: false, cards: [{ card: { id: id('kpi'), kind: 'kpi-strip' } }] }) };
const DISPATCH = { order: 20, row: () => row({ cards: [{ card: makeChart({ metricKey: 'dispatch', chartType: 'area', stacked: true }) }] }) };
const NOTES = { order: 1000, row: () => row({ cards: [{ card: { id: id('notes'), kind: 'notes' } }] }) };
const meritOrder = (): Card => ({ id: id('merit'), kind: 'merit-order' });

/** The rows with charts of the dashboard itself; the cards that functions offer state their own place among them. */
function ownRows(layout: ResultLayout, results: RunResults): { order: number; row: () => Row }[] {
  if (layout === 'network') {
    return [KPIS, { order: 30, row: () => row({ cards: [{ card: { id: id('map'), kind: 'map' } }] }) }, NOTES];
  }
  if (layout === 'market') {
    // Rule-based clearing has no economics of an optimisation, but dispatch and system price come from the simulation.
    return [KPIS, DISPATCH, { order: 30, row: () => row({ cards: [{ card: makeChart({ metricKey: 'system_price' }) }, { card: meritOrder() }] }) }, NOTES];
  }
  // Storage units in the details (a run just solved), or any value in the series that is ready (a stored run has no details).
  const hasStorage =
    (results.assetDetails && Object.values(results.assetDetails.storageUnits || {}).length > 0) ||
    (results.storageSeries?.some((p) => p.charge > 0 || p.discharge > 0 || p.state > 0) ?? false);
  return [
    KPIS,
    DISPATCH,
    // Demand, price and, with storage, its state of charge side by side.
    {
      order: 90,
      row: () => row({
        cards: [
          { card: makeChart({ metricKey: 'load' }) },
          { card: makeChart({ metricKey: 'system_price' }) },
          ...(hasStorage ? [{ card: makeChart({ metricKey: 'storage_soc_by_carrier' }) }] : []),
        ],
      }),
    },
    // Two pivot charts to start from: unlike the metric charts they plot any component and column.
    {
      order: 100,
      row: () => row({
        cards: [
          { card: makePivot({ valueAttribute: 'p', chartType: 'area', stacked: true }) },
          { card: makePivot({ valueAttribute: 'p_nom_opt', chartType: 'grouped-bar', stacked: false, timeframe: 'aggregated' }) },
        ],
      }),
    },
    {
      order: 110,
      row: () => row({
        cards: [
          { card: makeChart({ metricKey: 'dispatch', chartType: 'donut' }) },
          { card: makeChart({ metricKey: 'dispatch_by_gen', chartType: 'donut' }) },
        ],
      }),
    },
    {
      order: 120,
      row: () => row({
        cards: [
          { card: { id: id('dur-load'), kind: 'duration-curve', source: 'load' } },
          { card: { id: id('dur-price'), kind: 'duration-curve', source: 'price' } },
        ],
      }),
    },
    { order: 150, row: () => row({ cards: [{ card: meritOrder() }, { card: makeChart({ metricKey: 'curtailment', chartType: 'line' }) }] }) },
    NOTES,
  ];
}

export function buildResultPreset(results: RunResults, model?: WorkbookModel | null): DashboardLayout {
  // A power flow or an N-1 study has no dispatch, cost or price, so the standard charts would be empty.
  const layout: ResultLayout = results.powerFlow || results.contingency ? 'network' : results.marketSimulation ? 'market' : 'run';
  const rows: PlacedRow[] = ownRows(layout, results).map((r) => ({ order: r.order, row: r.row() }));
  for (const card of resultCards()) {
    const place = card.places?.[layout];
    if (!place || (place.shows && !place.shows(results, model))) continue;
    rows.push({ order: place.order, row: row({ ...place.height?.(results, model), cards: [{ card: { id: id(card.kind), kind: card.kind } }] }) });
  }
  rows.sort((a, b) => a.order - b.order);
  return { rows: rows.map((r) => r.row.row), cards: rows.flatMap((r) => r.row.cards) };
}
