/**
 * Client for backend-stored RUN output series.
 *
 * "View result" loads the LIGHT analytics bundle, which strips the heavy
 * per-component output series (`outputs.series = null`) and lists their sheet
 * names in `outputs.seriesSheets`. The cards that read raw series (the pivot and
 * the set-point duals) pull them from the run db on demand through this module;
 * per-asset metrics and details are NOT derived from them in the browser - the
 * server serves those (`features/studies/results/api/resultsDerived.ts`).
 *
 * Mirror of the session-series client in `session.ts`, but scoped to a stored run
 * (`/api/runs/{name}/series/{sheet}`) instead of the live editor session.
 */
import { API_BASE } from 'lib/constants';
import type { GridRow, RunResults } from 'lib/types';
import type { DownsampleAgg, SeriesWindow } from 'features/core/session/api/session';

// Above any realistic snapshot count (≈ 100 years hourly) so the backend's
// `downsample` no-ops and we get the series at FULL resolution. Downsampling
// here would be incorrect: the donut + sum-reducer charts integrate each row
// over `snapshotWeight` hours, so a mean-bucketed series undercounts energy /
// emissions totals. Per-snapshot fidelity is required, not optional.
const FULL_RESOLUTION = 100_000_000;

/**
 * Default per-asset chart window (hours): one week. A per-asset chart loads +
 * renders only this much temporal data by default — a long run with one series
 * per asset froze the tab when loading every snapshot. The user widens it by
 * dragging the chart's timeline slider (which spans the whole run); there is no
 * separate window control.
 */
export const DEFAULT_CHART_WINDOW_HOURS = 168;

/**
 * The full run's snapshot timeline (one `{timestamp}` per snapshot), taken from
 * the longest full-length system series in the (possibly light) bundle. Per-
 * asset series are hydrated lazily and may be shorter than the run, so charts
 * use THIS for the slider's domain — letting the user scrub/extend across the
 * whole run even before the data for the later part has loaded.
 */
export function fullRunTimeline(results: RunResults | null): Array<{ timestamp?: string }> {
  if (!results) return [];
  const candidates: Array<Array<{ timestamp?: string }>> = [
    results.dispatchSeries, results.systemPriceSeries,
    results.systemEmissionsSeries, results.storageSeries,
  ].filter(Boolean) as Array<Array<{ timestamp?: string }>>;
  let best: Array<{ timestamp?: string }> = [];
  for (const s of candidates) if (s.length > best.length) best = s;
  return best;
}

/**
 * Resolve a chart's stored `endIndex` to a concrete full-run index. A preset's
 * "unbounded" sentinel (>= total) resolves to the default window (1 week) for
 * per-asset charts, or the whole run for `system` charts (those are already
 * loaded full + small). A real stored index (the user moved the slider) is
 * honoured. `totalSnaps` is `fullRunTimeline(...).length`.
 */
export function effectiveEndIndex(
  focusType: string,
  endIndex: number,
  totalSnaps: number,
  snapshotWeight: number,
): number {
  if (totalSnaps <= 0) return 0;
  if (endIndex >= totalSnaps) {
    if (focusType === 'system') return totalSnaps - 1;
    const def = Math.min(Math.max(1, Math.ceil(DEFAULT_CHART_WINDOW_HOURS / (snapshotWeight || 1))), totalSnaps);
    return def - 1;
  }
  return Math.max(0, Math.min(endIndex, totalSnaps - 1));
}

/** A windowed slice of a stored run's output time-series sheet. Same wire shape
 *  as the session window — both are served by `run_store.run_series_window`. */
export async function getRunSeriesWindow(
  runName: string,
  sheet: string,
  opts: { start?: number; end?: number; columns?: string[]; maxPoints?: number; agg?: DownsampleAgg } = {},
): Promise<SeriesWindow> {
  const params = new URLSearchParams();
  if (opts.start != null) params.set('start', String(opts.start));
  if (opts.end != null) params.set('end', String(opts.end));
  if (opts.columns?.length) params.set('columns', opts.columns.join(','));
  if (opts.maxPoints != null) params.set('maxPoints', String(opts.maxPoints));
  if (opts.agg) params.set('agg', opts.agg);
  const qs = params.toString();
  const resp = await fetch(
    `${API_BASE}/api/runs/${encodeURIComponent(runName)}/series/${encodeURIComponent(sheet)}${qs ? `?${qs}` : ''}`,
  );
  if (!resp.ok) throw new Error(`Run series fetch failed (HTTP ${resp.status})`);
  return resp.json() as Promise<SeriesWindow>;
}

/**
 * Normalise a series window's rows to the shape the pivot and duals read: each
 * row carries a `snapshot` index. Canonical runs already use `snapshot`; remap
 * defensively when the stored index column is named differently (older
 * `name` / `datetime` indices).
 */
export function seriesRowsFromWindow(window: Pick<SeriesWindow, 'indexCol' | 'rows'>): GridRow[] {
  if (!Array.isArray(window.rows)) return [];
  if (window.indexCol === 'snapshot') return window.rows;
  return window.rows.map((row) => {
    const { [window.indexCol]: idx, ...rest } = row as Record<string, unknown>;
    return { snapshot: idx, ...rest } as GridRow;
  });
}

/**
 * Fetch a set of output series sheets, each windowed to its own first-`end`
 * snapshots (`end` null = whole run), and assemble the `outputs.series` map
 * the pivot expects: sheet name → rows, each keyed by component name
 * plus a `snapshot` index. FULL resolution WITHIN each window so donut/sum
 * totals stay exact. Per-sheet windows let different charts pull different
 * lengths of the same sheet (the caller requests the max each sheet needs).
 *
 * Sheets that fail to load are skipped (their charts stay empty) rather than
 * failing the whole hydration.
 */
export async function fetchRunOutputSeriesWindows(
  runName: string,
  items: Array<{ sheet: string; end: number | null }>,
): Promise<Record<string, GridRow[]>> {
  const windows = await Promise.all(
    items.map(({ sheet, end }) =>
      getRunSeriesWindow(runName, sheet, { end: end ?? undefined, maxPoints: FULL_RESOLUTION }).catch(() => null),
    ),
  );
  const series: Record<string, GridRow[]> = {};
  items.forEach(({ sheet }, i) => {
    const w = windows[i];
    if (!w) return;
    series[sheet] = seriesRowsFromWindow(w);
  });
  return series;
}
