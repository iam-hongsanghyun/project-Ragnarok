import React from 'react';
import { LatLngBoundsExpression } from 'leaflet';
import {
  AnalyticsFocus, AnalyticsSubTab, ChartSectionConfig, GridRow, PathwayConfig, RunResults, TimeSeriesRow, TimeSeriesSeries, WorkbookModel,
} from 'app/types';
import { AnalyticsDashboard } from './AnalyticsDashboard';
import type { AssetKind } from 'results/results/analytics/api/resultsDerived';
import { buildResultPreset } from 'results/results/analytics/logic/dashboard/resultPreset';
import { cardKinds } from './useDashboardLayout';
import { PRESETS } from 'results/results/analytics/logic/dashboard/presets';

interface Props {
  results: RunResults;
  filename: string;
  model: WorkbookModel;
  bounds: LatLngBoundsExpression | null;
  busIndex: Record<string, GridRow>;
  analyticsFocus: AnalyticsFocus;
  setAnalyticsFocus: (focus: AnalyticsFocus) => void;
  chartSections: ChartSectionConfig[];
  setChartSections: React.Dispatch<React.SetStateAction<ChartSectionConfig[]>>;
  dispatchRows: TimeSeriesRow[];
  dispatchSeries: TimeSeriesSeries[];
  storageRows: TimeSeriesRow[];
  subTab: AnalyticsSubTab;
  currencySymbol: string;
  pathwayConfig?: PathwayConfig;
  onSelectedPeriodChange?: (period: number) => void;
  /** Lazily hydrate only the output-series sheets the dashboard's per-asset
   *  charts need, each at the max snapshot count requested (light "View"
   *  bundles strip them). */
  onNeedSeries?: (windows: Record<string, number>) => void;
  onNeedAssets?: (kinds: Partial<Record<AssetKind, number>>) => void;
  /** Loading / error state of the selected investment period's server payload. */
  periodStatus?: { period: number | null; loading: boolean; error: string | null };
  /** Stored-run name backing these results (for parametrised statistics queries); null when unsaved. */
  runName?: string | null;
}

function EmptyAnalytics() {
  return (
    <div className="analytics-empty">
      <h3>No run loaded</h3>
      <p>
        Results, scenario comparisons, and per-asset drill-downs appear here after a solve completes. Run the case from the top-bar, or open a stored run from History.
      </p>
    </div>
  );
}

export { EmptyAnalytics };

const ANALYTICS_STORAGE_KEY = 'ragnarok:dashboard:analytics';
const RESULT_STORAGE_KEY = 'ragnarok:dashboard:result';

export function AnalyticsPane({
  results, model, bounds, busIndex,
  analyticsFocus, setAnalyticsFocus,
  dispatchRows, dispatchSeries,
  storageRows,
  subTab,
  currencySymbol,
  pathwayConfig,
  onSelectedPeriodChange,
  onNeedSeries,
  onNeedAssets,
  periodStatus,
  runName,
}: Props) {
  const resultStorageKey = results.powerFlow || results.contingency
    ? `${RESULT_STORAGE_KEY}:network`
    : results.marketSimulation ? `${RESULT_STORAGE_KEY}:market` : RESULT_STORAGE_KEY;
  const resultLayout = subTab === 'Result' ? buildResultPreset(results, model) : null;
  return (
    <div className="pane analytics-pane">
      {results.pathway?.enabled && results.pathway.periods.length > 0 && (() => {
        // The displayed result owns its period selection (App derives it from the
        // result's own periods) — the editor's pathway config may describe a
        // different model than the one being viewed.
        const active = results.pathway.selectedPeriod ?? results.pathway.periods[0];
        return (
          <section className="chart-card" style={{ marginBottom: 16 }}>
            <div className="chart-card-header">
              <div>
                <h3>Pathway period</h3>
                <p>
                  Every figure below is read from the server for the selected investment period
                  (inactive assets masked, costs weighted by the period's objective weight).
                </p>
                {periodStatus?.loading && <p aria-busy="true">Loading {periodStatus.period}…</p>}
                {periodStatus?.error && (
                  <p role="alert" className="sg-error-text">
                    Could not load {periodStatus.period}: {periodStatus.error}. Showing the whole horizon.
                  </p>
                )}
              </div>
              <div className="period-pill-row">
                {results.pathway.periods.map((period) => (
                  <button
                    key={period}
                    className={`tb-btn period-pill${period === active ? '' : ' tb-btn--muted'}`}
                    onClick={() => onSelectedPeriodChange?.(period)}
                  >
                    {period}
                  </button>
                ))}
              </div>
            </div>
          </section>
        );
      })()}

      {/* Both Result and Analytics now use the same dashboard engine.
       * They differ only in storage key (independent localStorage) and
       * the initial layout (curated for Result, the first preset for
       * Analytics so Reset restores a real dashboard, not a blank pane). */}
      {(subTab === 'Result' || subTab === 'Analytics') && (
        <AnalyticsDashboard
          /* A new dashboard for another tab, layout kind, run or set of cards: the hook reads its storage when it mounts. */
          key={resultLayout ? `Result|${resultStorageKey}|${runName ?? ''}|${cardKinds(resultLayout).join()}` : subTab}
          results={results}
          model={model}
          bounds={bounds}
          busIndex={busIndex}
          dispatchRows={dispatchRows}
          dispatchSeries={dispatchSeries}
          storageRows={storageRows}
          currencySymbol={currencySymbol}
          analyticsFocus={analyticsFocus}
          onFocusChange={setAnalyticsFocus}
          /* Both dashboards persist (and so travel with the project). Result
           * uses a slot per preset kind, as the network-study and market
           * presets are different layouts from the standard one. */
          storageKey={subTab === 'Result' ? resultStorageKey : ANALYTICS_STORAGE_KEY}
          initialLayout={resultLayout ?? PRESETS[0].build()}
          followRun={!!resultLayout}
          showPresets={subTab === 'Analytics'}
          onNeedSeries={onNeedSeries}
          onNeedAssets={onNeedAssets}
          runName={runName}
        />
      )}
    </div>
  );
}
