/**
 * Analytics dashboard — wires PyPSA-specific cards into the generic
 * Dashboard grid plus a toolbar for layout edit / save / load.
 *
 * Charts, the map and the run notes are its own; every other card is offered by the
 * function that makes the result (`app/runs/resultCards`).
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
import { Dashboard, newId } from './Dashboard';
import { isKind, type Card, type DashboardLayout, type PivotChartConfig } from 'results/results/analytics/logic/dashboard/types';
import { useDashboardLayout } from './useDashboardLayout';
import { PRESETS } from 'results/results/analytics/logic/dashboard/presets';
import { effectiveEndIndex, fullRunTimeline } from 'app/runs/api/runs';
import { fetchRunAnalysis, type AssetKind } from 'app/runs/api/resultsDerived';
import { useExperimentalSwitch } from 'app/project_settings/ExperimentalSwitch';
import { resultCard, resultCards } from 'app/runs/resultCards';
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

/** Kinds offered from an empty placeholder cell's "+" menu. The Pivot chart is
 *  the primary chart builder; the legacy metric chart stays available. */
const OWN_CARDS = [
  { kind: 'pivot', label: 'Pivot chart' },
  { kind: 'chart', label: 'Metric chart' },
  { kind: 'map',   label: 'Map' },
  { kind: 'notes', label: 'Run notes' },
];

/** The dashboard's own cards, then those that functions offer. */
const addableCards = (experimentalOn: boolean) => [
  ...OWN_CARDS,
  ...resultCards()
    .flatMap(({ kind, addable }) => (addable && (experimentalOn || !addable.experimental) ? [{ kind, ...addable }] : []))
    .sort((a, b) => a.order - b.order)
    .map(({ kind, label }) => ({ kind, label })),
];

function createCard(kind: string): Card {
  switch (kind) {
    case 'chart': return newChartCard();
    case 'map':   return newMapCard();
    case 'notes': return newNotesCard();
    case 'pivot': return newPivotCard();
    default:      return { id: newId(kind), kind };
  }
}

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
      if (isKind(card, 'pivot')) {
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
        c.id === cardId && isKind(c, 'chart') ? { ...c, config: next } : c,
      ),
    });

  const updatePivotConfig = (cardId: string, next: PivotChartConfig) =>
    setLayout({
      ...layout,
      cards: layout.cards.map((c) =>
        c.id === cardId && isKind(c, 'pivot') ? { ...c, config: next } : c,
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
  const needsTotals = layout.cards.some((c) => resultCard(c.kind)?.totals);
  const totals = useAsync(
    runName && needsTotals ? `${runName}|totals|${selectedPeriod ?? ''}` : null,
    () => fetchRunAnalysis(runName as string, 'totals', { period: selectedPeriod }),
  );

  const renderCard = (card: Card): React.ReactNode => {
    try {
      if (isKind(card, 'chart')) {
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
      }
      if (isKind(card, 'pivot')) {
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
      }
      if (card.kind === 'map') {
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
      }
      if (card.kind === 'notes') {
        return (
          <ul className="dashboard-notes">
            {results.narrative.length === 0 && <li className="dashboard-notes-empty">No notes from this run.</li>}
            {results.narrative.map((item, i) => <li key={`${i}-${item}`}>{item}</li>)}
          </ul>
        );
      }
      const offered = resultCard(card.kind);
      if (offered) return offered.render({ card, results, model, currencySymbol, runName: runName ?? null, period: selectedPeriod, totals: totals.data ?? null });
    } catch (err) {
      return <p className="dashboard-cell-missing">Card failed to render.</p>;
    }
    // A saved dashboard can hold a card that is gone, such as the comparison of PPA shapes.
    return <p className="dashboard-cell-missing">This card is no longer part of the app ({card.kind}). Remove it from the dashboard.</p>;
  };

  const cardTitle = (card: Card): string => {
    if (card.title) return card.title;
    if (isKind(card, 'pivot')) {
      const cfg = card.config;
      if (!cfg.valueAttribute) return 'Empty chart';
      const grp = cfg.groupBy.length ? ` by ${cfg.groupBy.join(' + ')}` : '';
      const tf = cfg.chartType !== 'donut' && cfg.timeframe && cfg.timeframe !== 'hourly' ? ` · ${cfg.timeframe}` : '';
      return `${cfg.sheet} · ${cfg.valueAttribute}${grp}${tf}`;
    }
    if (isKind(card, 'chart')) {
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
    }
    const title = resultCard(card.kind)?.title;
    return typeof title === 'function' ? title(card) : title ?? 'Card';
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
        addableCards={addableCards(experimentalOn)}
        createCard={createCard}
      />
    </div>
  );
}
