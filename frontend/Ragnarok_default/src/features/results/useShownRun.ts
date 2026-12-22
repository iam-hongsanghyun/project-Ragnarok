import { useEffect, useMemo, useRef, useState } from 'react';
import type { WorkingModel } from 'features/core/session/useWorkingModel';
import type { AppSettings } from 'features/core/settings/logic/types';
import type { RunControls } from 'features/run/scenarios/useRunControls';
import { fetchRunOutputSeriesWindows } from 'features/run/store/api';
import { AnalyticsFocus, AnalyticsSubTab, ChartSectionConfig, GridRow, RunResults, TimeSeriesRow, TimeSeriesSeries, WorkbookModel } from 'lib/types';
import { carrierColor, getBounds, getBusIndex, orderByCarrierRows, stringValue } from 'lib/utils/helpers';
import { createEmptyWorkbook } from 'lib/workbook/workbook';
import { useAsync } from 'shared/hooks/useAsync';
import { usePersistedState } from 'shared/hooks/usePersistedState';
import { AssetKind, fetchRunAssetKind, fetchRunPeriod } from './api/resultsDerived';
import { emptyAssetDetails, normalizeSeriesPoint, statisticsForPeriod } from './logic/analytics';

/** Workbook sheets that hold each focusable asset type (per-asset details come from the server). */
const ASSET_SHEETS_OF_FOCUS: Record<string, string[]> = {
  generator: ['generators'],
  bus: ['buses'],
  storageUnit: ['storage_units'],
  store: ['stores'],
  branch: ['lines', 'links', 'transformers'],
  process: ['processes'],
  shuntImpedance: ['shunt_impedances'],
};

/** The run whose results are on the screen: its payload, the parts fetched on demand, and what the charts look at. */
export function useShownRun({
  workingModel, runControls, settings,
}: {
  workingModel: WorkingModel;
  runControls: RunControls;
  settings: AppSettings;
}) {
  const { model } = workingModel;
  const { pathwayConfig } = runControls;

  // Persisted so the analytics sub-tab the user last viewed sticks across tab
  // navigation and reloads — never auto-yanked back to a default.
  const [analyticsSubTab, setAnalyticsSubTab] = usePersistedState<AnalyticsSubTab>('ui:analytics-subtab', 'Result');

  const [results, setResults] = useState<RunResults | null>(null);
  // Topology snapshot taken at the moment `results` were produced/restored.
  // Analytics (map, asset derivation) must reflect the run that owns the
  // displayed results, not the live model the user may have since edited.
  const [resultsModel, setResultsModel] = useState<WorkbookModel | null>(null);

  // Persisted so the asset the user was inspecting (system / a bus / a
  // generator …) survives tab navigation and reloads. Only the safety effect
  // below clears it — and only when that asset is genuinely absent from the
  // current results.
  const [analyticsFocus, setAnalyticsFocus] = usePersistedState<AnalyticsFocus>('ui:analytics-focus', { type: 'system' });
  const [chartSections, setChartSections] = usePersistedState<ChartSectionConfig[]>('ui:app:chart-sections', []);

  // Name of the backend run currently shown in the viewer — drives the
  // Comparison "active" column highlight. Set after a run completes (to the
  // newest stored meta) and when opening a stored run.
  const [activeRunName, setActiveRunName] = usePersistedState<string | null>('ui:app:active-run-name', null);
  // Per-component output series fetched on demand for the active run. The light
  // "View" bundle strips them (`outputs.series = null`); without them the
  // per-asset analytics (generator / storage / bus / branch charts and the map
  // asset-detail popups) derive empty. Cached for one run at a time; refetched
  // when `activeRunName` changes. See the hydration effect + `displayResults`.
  // Per-run cache of hydrated output series. `series[sheet]` holds the rows;
  // `ends[sheet]` records how many snapshots that sheet was fetched at, so a
  // chart whose slider extends past it triggers a longer refetch.
  const [hydratedRunSeries, setHydratedRunSeries] = useState<
    { runName: string; series: Record<string, GridRow[]>; ends: Record<string, number> } | null
  >(null);
  // Per output-series sheet, the MAX number of snapshots the displayed analytics
  // layout's per-asset charts need loaded (each chart's slider right edge).
  // Driven by the dashboard. Empty {} for system-only layouts → no hydration
  // fetch, so the common result view stays instant.
  const [neededRunWindows, setNeededRunWindows] = useState<Record<string, number>>({});

  const [validateResult, setValidateResult] = useState<{
    valid: boolean;
    errors: string[];
    warnings: string[];
    notes: string[];
    snapshotCount: number;
    networkSummary: Record<string, number>;
  } | null>(null);

  // Topology that owns the currently displayed results: the snapshot taken at
  // run/restore time when available, else the live model (e.g. before any run).
  // A restored/imported topology can be PARTIAL — an external results file may
  // carry no `lines` / `transformers` / `stores` sheet at all, and the light
  // analytics view only ships the sheets that exist. Spread it over an empty
  // workbook so EVERY component sheet is guaranteed an array; analytics cards
  // (which already treat an empty sheet as "no components") then never hit
  // `undefined.map`. The live `model` is already full, so it passes through.
  const analyticsModel = useMemo(
    () => (resultsModel ? { ...createEmptyWorkbook(), ...resultsModel } : model),
    [resultsModel, model],
  );
  // The period shown belongs to the DISPLAYED result: the editor's selection is
  // honoured only when this result has that period, so viewing a stored run never
  // depends on (or needs to rewrite) the editor's pathway config.
  const selectedPeriod: number | null = useMemo(() => {
    const pathway = results?.pathway?.enabled ? results.pathway : null;
    if (!pathway) return null;
    const preferred = pathwayConfig.selectedPeriod ?? pathway.selectedPeriod;
    if (preferred !== null && pathway.periods.includes(preferred)) return preferred;
    return pathway.periods[0] ?? null;
  }, [results?.pathway, pathwayConfig.selectedPeriod]);

  // One investment period of a pathway run is a SERVER payload: the period's slice of
  // n.statistics (inactive assets masked, money x the period's objective weight, energy
  // summed), `GET /api/runs/{name}/period/{period}`. The browser derives nothing; it shows
  // the loading and error state of that request next to the period selector.
  const periodQuery = useAsync(
    activeRunName && selectedPeriod !== null
      ? `${activeRunName}|${selectedPeriod}|${settings.currencySymbol}`
      : null,
    () => fetchRunPeriod(activeRunName as string, selectedPeriod as number, settings.currencySymbol),
  );
  const periodStatus = useMemo(
    () => ({ period: selectedPeriod, loading: periodQuery.loading, error: periodQuery.error }),
    [selectedPeriod, periodQuery.loading, periodQuery.error],
  );

  // Per-asset detail records (`results.assetDetails`) the cards that still read them need
  // (the map's nodal prices), served by `GET /api/runs/{name}/assets`.
  // The dashboard reports which asset kinds its layout needs and how many snapshots.
  const [neededAssetKinds, setNeededAssetKinds] = useState<Partial<Record<AssetKind, number>>>({});
  const assetKindsKey = JSON.stringify(neededAssetKinds);
  const assetDetailsQuery = useAsync(
    activeRunName && Object.keys(neededAssetKinds).length > 0
      ? `${activeRunName}|${selectedPeriod ?? ''}|${settings.currencySymbol}|${assetKindsKey}`
      : null,
    async () => {
      const details = emptyAssetDetails();
      const record = details as unknown as Record<string, Record<string, unknown>>;
      for (const [kind, end] of Object.entries(neededAssetKinds) as Array<[AssetKind, number]>) {
        const items = await fetchRunAssetKind(activeRunName as string, kind, settings.currencySymbol, { period: selectedPeriod, end });
        for (const item of items) record[kind][(item as { name: string }).name] = item;
      }
      return details;
    },
  );

  const displayResults = useMemo(() => {
    if (!results) return null;
    // In the light "View" bundle the per-component output series are stripped
    // (`outputs.series === null`) and fetched back on demand. Splice in any
    // we've hydrated for THIS run (the pivot and set-point cards read them); the
    // system charts read inline aggregates and need none.
    const baseOutputs = results.outputs;
    const canHydrate =
      !!baseOutputs && !baseOutputs.series &&
      !!hydratedRunSeries && hydratedRunSeries.runName === activeRunName &&
      Object.keys(hydratedRunSeries.series).length > 0;
    const stored: RunResults = canHydrate
      ? { ...results, outputs: { ...baseOutputs!, series: hydratedRunSeries!.series } }
      : results;
    const activePathway = stored.pathway?.enabled ? stored.pathway : null;
    // A pathway run shows the SELECTED period's server payload. While it loads (or if it
    // fails) the whole-horizon payload stays on screen and the status says so; a payload
    // left over from another period is not shown under this period's label.
    const period = activePathway && periodQuery.data?.result.pathway?.selectedPeriod === selectedPeriod
      ? periodQuery.data.result
      : null;
    const base: RunResults = period
      ? { ...stored, ...period, outputs: stored.outputs, pluginAnalytics: stored.pluginAnalytics }
      : stored;
    return {
      ...base,
      assetDetails: assetDetailsQuery.data ?? emptyAssetDetails(),
      ...(activePathway ? {
        pathway: { ...(base.pathway ?? activePathway), selectedPeriod },
        statistics: statisticsForPeriod(base.statistics, selectedPeriod),
      } : {}),
    };
  }, [results, hydratedRunSeries, activeRunName, periodQuery.data, selectedPeriod, assetDetailsQuery.data]);

  // Hydrate the active run's stripped per-component output series ON DEMAND.
  // The light "View" bundle ships `outputs.series = null` to render instantly;
  // per-asset analytics need the real series. Fetch ONLY the sheets the
  // displayed dashboard needs, each at the MAX window its charts ask for
  // (`neededRunWindows`, driven by each chart's gear) — pulling + client-
  // deriving the whole bundle on every view froze the tab on large runs.
  // System-only layouts need nothing, so the common result view does zero work
  // here. Fetched sheets merge into a per-run cache; revisiting is free.
  useEffect(() => {
    const outputs = results?.outputs;
    if (!outputs || outputs.series || !activeRunName) return;
    const sheets = Object.keys(neededRunWindows);
    if (sheets.length === 0) return;
    // Per sheet, the snapshot count the layout needs loaded. Fetch a sheet only
    // when it's absent OR cached at a SHORTER window than now requested (then
    // refetch longer — the longer series covers shorter-window charts, which
    // clamp their display down to their own slider range).
    const available = new Set(outputs.seriesSheets ?? []);
    const cache = hydratedRunSeries?.runName === activeRunName ? hydratedRunSeries : null;
    const toFetch: Array<{ sheet: string; end: number }> = [];
    for (const sheet of sheets) {
      if (!available.has(sheet)) continue;
      const end = neededRunWindows[sheet];
      const cachedEnd = cache?.ends[sheet];
      if (!cache || !(sheet in cache.series) || cachedEnd === undefined || cachedEnd < end) {
        toFetch.push({ sheet, end });
      }
    }
    if (toFetch.length === 0) return;
    const runName = activeRunName;
    let cancelled = false;
    void fetchRunOutputSeriesWindows(runName, toFetch)
      .then((fetched) => {
        if (cancelled) return;
        setHydratedRunSeries((prev) => {
          const same = prev?.runName === runName ? prev : null;
          const series = { ...(same?.series ?? {}), ...fetched };
          const ends = { ...(same?.ends ?? {}) };
          for (const { sheet, end } of toFetch) if (sheet in fetched) ends[sheet] = end;
          return { runName, series, ends };
        });
      })
      .catch(() => { /* leave per-asset charts empty — system charts still render */ });
    return () => { cancelled = true; };
  }, [results, activeRunName, neededRunWindows, hydratedRunSeries]);

  // Map geometry for the analytics view follows the results-owning topology.
  const analyticsBounds = useMemo(() => getBounds(analyticsModel), [analyticsModel.buses]);  // eslint-disable-line react-hooks/exhaustive-deps
  const analyticsBusIndex = useMemo(() => getBusIndex(analyticsModel), [analyticsModel.buses]);  // eslint-disable-line react-hooks/exhaustive-deps

  const resultsEverLoadedRef = useRef(false);
  useEffect(() => {
    // Reset focus to 'system' when results disappear or the previously-focused
    // asset is no longer present. Guarded so we never call setState if the
    // focus is already 'system' (otherwise a new {type:'system'} object would
    // trigger an infinite re-render loop on every effect tick).
    if (displayResults) resultsEverLoadedRef.current = true;
    if (analyticsFocus.type === 'system') return;
    // Right after boot the restored focus must survive until results have had a
    // chance to load; only a loss of results loaded in this page resets it.
    if (!displayResults) {
      if (resultsEverLoadedRef.current) setAnalyticsFocus({ type: 'system' });
      return;
    }
    if (analyticsFocus.type === 'generator' && displayResults.assetDetails.generators[analyticsFocus.key]) return;
    if (analyticsFocus.type === 'bus' && displayResults.assetDetails.buses[analyticsFocus.key]) return;
    if (analyticsFocus.type === 'storageUnit' && displayResults.assetDetails.storageUnits[analyticsFocus.key]) return;
    if (analyticsFocus.type === 'store' && displayResults.assetDetails.stores[analyticsFocus.key]) return;
    if (analyticsFocus.type === 'branch' && displayResults.assetDetails.branches[analyticsFocus.key]) return;
    // A stored run serves per-asset details from the server (WA7), so a light
    // bundle (empty assetDetails) keeps the focus while the asset is in the model.
    if (activeRunName) {
      const sheets = ASSET_SHEETS_OF_FOCUS[analyticsFocus.type] ?? [];
      const focusKey = analyticsFocus.key;
      if (sheets.some((sheet) => (analyticsModel[sheet] ?? []).some((row) => stringValue(row.name) === focusKey))) return;
    }
    setAnalyticsFocus({ type: 'system' });
  }, [displayResults, analyticsFocus, setAnalyticsFocus, activeRunName, analyticsModel]);

  // ── Metric series derived data ────────────────────────────────────────────

  const rawSystemDispatchRows: TimeSeriesRow[] = (displayResults?.dispatchSeries || []).map(normalizeSeriesPoint);
  const systemDispatchRows: TimeSeriesRow[] = rawSystemDispatchRows;
  const inferredDispatchKeys = Array.from(
    new Set(systemDispatchRows.flatMap((row) => Object.keys(row).filter((key) => !['label', 'timestamp', 'total', 'period'].includes(key)))),
  );
  const dispatchKeys =
    inferredDispatchKeys.length > 0
      ? orderByCarrierRows(model.carriers, inferredDispatchKeys)
      : (displayResults?.carrierMix || []).map((item) => item.label).filter(Boolean);
  const systemDispatchSeries: TimeSeriesSeries[] = dispatchKeys.map((key) => ({ key, label: key, color: carrierColor(key) }));

  const storageRows: TimeSeriesRow[] = (displayResults?.storageSeries || []).map((point) => ({ label: point.label, timestamp: point.timestamp, charge: point.charge, discharge: point.discharge, state: point.state }));

  // Seed a default chart card when results first arrive; don't reset on map-focus changes.
  useEffect(() => {
    if (!displayResults) {
      setChartSections([]);
      return;
    }
    setChartSections([
      {
        id: 1,
        focusType: 'system',
        focusKeys: [],
        groupBy: 'carrier',
        busFilter: [],
        carrierFilter: [],
        metricKey: 'dispatch',
        chartType: 'area',
        timeframe: 'hourly',
        startIndex: 0,
        endIndex: Math.max((displayResults.dispatchSeries.length || 1) - 1, 0),
        stacked: true,
      },
    ]);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [displayResults]);

  return {
    analyticsSubTab, setAnalyticsSubTab, results, setResults, setResultsModel, analyticsFocus, setAnalyticsFocus, chartSections, setChartSections,
    activeRunName, setActiveRunName, setHydratedRunSeries, setNeededRunWindows, setNeededAssetKinds, validateResult, setValidateResult,
    analyticsModel, analyticsBounds, analyticsBusIndex, selectedPeriod, periodStatus, displayResults, systemDispatchRows, systemDispatchSeries,
    storageRows,
  };
}

export type ShownRun = ReturnType<typeof useShownRun>;
