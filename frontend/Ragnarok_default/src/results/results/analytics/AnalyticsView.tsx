/**
 * Analytics view — results dashboard with sub-tab routing.
 *
 * Sub-tabs: Validation · Result · Analytics · Comparison · Log. No file ops,
 * no run knobs — those live in Model and Settings respectively.
 *
 * The view file is a thin shell: layout + sub-tab routing only. Each
 * sub-tab body is its own feature file. Comparison reads straight from the
 * backend run metas (the single source of truth for run history) — there is
 * no browser-side history rail anymore.
 */
import React from 'react';
import type { AssetKind } from 'app/runs/api/resultsDerived';
import { LatLngBoundsExpression } from 'leaflet';
import {
  AnalyticsFocus,
  AnalyticsSubTab,
  BackendRunMeta,
  ChartSectionConfig,
  GridRow,
  PathwayConfig,
  RunResults,
  TimeSeriesRow,
  TimeSeriesSeries,
  WorkbookModel,
} from 'app/types';
import { ModelIssue } from 'app/validation/issue';
import { AnalyticsPane, EmptyAnalytics } from './dashboard/AnalyticsPane';
import { ComparisonPane } from './comparison/ComparisonPane';
import { AnalyticsSubnav } from './AnalyticsSubnav';
import { solvedText } from 'app/utils/solved';
import { LogPane } from 'app/server/LogPane';
import { ViewPaneHeader } from 'app/components/primitives';
import { use } from 'app/register/register';

const ValidationPane = use('check.ValidationPane');

interface ValidationResult {
  valid: boolean;
  errors: string[];
  warnings: string[];
  notes: string[];
  snapshotCount: number;
  networkSummary: Record<string, number>;
}

export interface AnalyticsViewProps {
  analyticsSubTab: AnalyticsSubTab;
  onAnalyticsSubTabChange: (s: AnalyticsSubTab) => void;

  // Validation
  validateResult: ValidationResult | null;
  modelIssues: ModelIssue[];
  onValidate: () => void;
  onRun: () => void;
  onNavigateToTable: (sheet: string, rowIndex: number) => void;
  /** Push the working model to the session before the network analysis reads it. */
  onSessionSync?: () => Promise<void>;

  // Results
  displayResults: RunResults | null;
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
  currencySymbol: string;
  pathwayConfig: PathwayConfig;
  onSelectedPeriodChange: (period: number) => void;
  /** Lazily hydrate the per-asset output-series sheets the dashboard needs,
   *  each at the max snapshot count requested (the chart's slider right edge). */
  onNeedSeries?: (windows: Record<string, number>) => void;
  onNeedAssets?: (kinds: Partial<Record<AssetKind, number>>) => void;
  /** Loading / error state of the selected investment period's server payload. */
  periodStatus?: { period: number | null; loading: boolean; error: string | null };

  // Comparison — backend metas are the single source of truth.
  backendRuns: BackendRunMeta[];
  activeRunName: string | null;
}

export function AnalyticsView(props: AnalyticsViewProps) {
  const { analyticsSubTab, displayResults, filename } = props;
  const solved = props.backendRuns.find((run) => run.name === props.activeRunName)?.solved;

  return (
    <div className="analytics-view">
      <div className="analytics-view-main" data-tour="analytics-view">
      <ViewPaneHeader variant="analytics">
        <AnalyticsSubnav
          subTab={analyticsSubTab}
          onChange={props.onAnalyticsSubTabChange}
          validateResult={props.validateResult}
          modelIssues={props.modelIssues}
        />
        {displayResults && analyticsSubTab !== 'Validation' && analyticsSubTab !== 'Log' && (
          <div className="inline-stats">
            <span>{filename}</span>
            {solved && <span title="What this run solved">{solvedText(solved)}</span>}
            <span>{displayResults.runMeta.snapshotCount} snapshots</span>
            <span>{Number(displayResults.runMeta.snapshotWeight.toFixed(2))}h weight</span>
            {displayResults.runMeta.sampling?.enabled && (
              <span>
                {displayResults.runMeta.sampling.mode === 'average'
                  ? `${displayResults.runMeta.sampling.blockCount} periods averaged (${displayResults.runMeta.sampling.blockSize} steps)`
                  : `${displayResults.runMeta.sampling.blockCount}×${displayResults.runMeta.sampling.blockSize} sampled of ${displayResults.runMeta.sampling.representedSnapshots}`}
              </span>
            )}
          </div>
        )}
      </ViewPaneHeader>

      {analyticsSubTab === 'Validation' && (
        <ValidationPane
          validateResult={props.validateResult}
          issues={props.modelIssues}
          onValidate={props.onValidate}
          onRun={props.onRun}
          onNavigate={props.onNavigateToTable}
          onSessionSync={props.onSessionSync}
        />
      )}

      {analyticsSubTab === 'Comparison' && (
        <ComparisonPane
          backendRuns={props.backendRuns}
          activeRunName={props.activeRunName}
          currencySymbol={props.currencySymbol}
        />
      )}

      {analyticsSubTab === 'Log' && <LogPane />}

      {(analyticsSubTab === 'Result' || analyticsSubTab === 'Analytics') && (
        !displayResults ? (
          <EmptyAnalytics />
        ) : (
          <AnalyticsPane
            results={displayResults}
            filename={filename}
            model={props.model}
            bounds={props.bounds}
            busIndex={props.busIndex}
            analyticsFocus={props.analyticsFocus}
            setAnalyticsFocus={props.setAnalyticsFocus}
            chartSections={props.chartSections}
            setChartSections={props.setChartSections}
            dispatchRows={props.dispatchRows}
            dispatchSeries={props.dispatchSeries}
            storageRows={props.storageRows}
            subTab={analyticsSubTab}
            currencySymbol={props.currencySymbol}
            pathwayConfig={props.pathwayConfig}
            onSelectedPeriodChange={props.onSelectedPeriodChange}
            onNeedSeries={props.onNeedSeries}
            onNeedAssets={props.onNeedAssets}
            periodStatus={props.periodStatus}
            runName={props.activeRunName}
          />
        )
      )}
      </div>
    </div>
  );
}
