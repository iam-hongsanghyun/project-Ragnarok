/**
 * NetworkToolsView — the network tools of the Forge: cluster and slice, and the panels of snap, merge, seasonal line rating,
 * temporal clustering and the written sample. `ForgeView` picks the tool; `operation` null = one of its own is shown.
 *
 * It stays mounted when another tool is picked, so that a preview is still there on return.
 */
import React, { useMemo, useState } from 'react';
import type { BackendRunMeta, GridRow, WorkbookModel } from 'app/types';
import { usePersistedState } from 'app/hooks/usePersistedState';
import { FORGE_CONFIG } from 'app/constants';
import { NumberDraftInput } from 'app/components/NumberDraftInput';
import { busColumns, rowsOf } from 'app/workbook/modelRows';
import type { ClusterResult } from 'component/network/reduction/api/cluster';
import { buildTargets, sheetSnappable, type OutsideEntry } from 'app/map/snap';
import { snapRows } from 'model/build/api/build';
import { TemporalClusterPanel } from 'model/time/TemporalClusterPanel';
import { HacOptions, DEFAULT_HAC, type HacOptionsValue } from './HacOptions';
import type { TemporalOptions, TemporalResult } from 'model/time/api/temporal';
import { SeasonalRatingPanel, type SeasonalRatingOptions, type SeasonalRatingResult } from '../line_rating/SeasonalRatingPanel';
import { SliceNetworkPanel } from './SliceNetworkPanel';
import { MergeNetworkPanel } from 'model/build/MergeNetworkPanel';
import { WriteSamplePanel } from 'model/time/WriteSamplePanel';
import { useNumberSetting } from 'app/hooks/useNumberSetting';

export type NetworkTool = 'snap' | 'cluster' | 'seasonalRating' | 'temporalCluster' | 'sliceNetwork' | 'mergeNetwork' | 'writeSample';

/** What the Forge passes on for these tools. */
export interface NetworkToolProps {
  /** Reduce the session model to fewer clustered buses; returns the reduced
   *  model for preview (no mutation). Absent ⇒ the cluster tool is read-only.
   *  `groupByColumn` groups buses by a workbook column instead of nClusters;
   *  `aggregateComponents` additionally collapses those one-ports by carrier. */
  onClusterPreview?: (opts: {
    nClusters: number;
    method: string;
    resolveConflicts: boolean;
    conflictStrategy: string;
    groupByColumn?: string;
    aggregateComponents?: string[];
    /** method `hac`: feature columns, distance metric, linkage. */
    hacFeatures?: string[];
    hacAffinity?: string;
    hacLinkage?: string;
  }) => Promise<ClusterResult>;
  /** Replace the working model with a previewed clustered model. */
  onClusterApply?: (model: WorkbookModel) => void;
  /** P35 — reduce the session model's time axis with n.cluster.temporal; returns a preview. */
  onTemporalPreview?: (opts: TemporalOptions) => Promise<TemporalResult>;
  /** Replace the working model with a previewed temporally-clustered model. */
  onTemporalApply?: (model: WorkbookModel) => void;
  /** Visible action: fill the snapshot weightings from the timestamp spacing (POST /api/model/set-weightings-from-spacing). */
  onSetWeightingsFromSpacing?: () => Promise<void> | void;
  /** Replace the working model with a model a session-side transform returned (slice, merge, written sample). */
  onReplaceModel?: (model: WorkbookModel, message: string) => void;
  /** Stored runs (History): the sources the merge tool can read a network from. */
  backendRuns?: BackendRunMeta[];
  /** The transforms read the session workbook: push the working model first. */
  onSessionSync?: () => Promise<void>;
  /** P18 — write `lines-s_max_pu` from summer/winter MVA ratings (PyPSA apply_seasonal_rating). */
  onApplySeasonalRating?(opts: SeasonalRatingOptions): Promise<SeasonalRatingResult>;
}

interface Props extends NetworkToolProps {
  /** The tool to show; null shows nothing. */
  operation: NetworkTool | null;
  model: WorkbookModel;
  sheetsWithRows: string[];
  onStatus: (message: string) => void;
  onApplySheets: (partial: Record<string, GridRow[]>) => void;
}

/** Components the reduction can collapse per merged bus. `id` is the PyPSA
 *  component name the backend expects. One-ports merge by carrier; Links merge
 *  parallel transmission corridors (same bus0→bus1 + carrier, e.g. DC links):
 *  capacity summed, loss capacity-weighted. */
const AGGREGATABLE_COMPONENTS: Array<{ id: string; label: string }> = [
  { id: 'Generator', label: 'Generators' },
  { id: 'StorageUnit', label: 'Storage units' },
  { id: 'Store', label: 'Stores' },
  { id: 'Load', label: 'Loads' },
  { id: 'ShuntImpedance', label: 'Shunt impedances' },
  { id: 'Link', label: 'Links (DC)' },
];

const CLUSTER_PALETTE = [
  '#4e79a7', '#f28e2b', '#e15759', '#76b7b2', '#59a14f',
  '#edc948', '#b07aa1', '#ff9da7', '#9c755f', '#bab0ab',
];

/** Dependency-free SVG scatter of the busmap: each original bus plotted at its
 *  x/y and coloured by the cluster it merges into, with a ring at each cluster
 *  centroid. Returns null when buses carry no coordinates (e.g. a modularity
 *  clustering on a coordinate-less network) — the counts preview still shows. */
function ClusterScatter({ model, busmap }: { model: WorkbookModel; busmap: Record<string, string> }) {
  const buses = rowsOf(model, 'buses')
    .map((r) => ({ name: String(r.name ?? ''), x: Number(r.x), y: Number(r.y) }))
    .filter((b) => b.name && Number.isFinite(b.x) && Number.isFinite(b.y));
  if (buses.length < 2) return null;
  const xs = buses.map((b) => b.x);
  const ys = buses.map((b) => b.y);
  const minX = Math.min(...xs), maxX = Math.max(...xs), minY = Math.min(...ys), maxY = Math.max(...ys);
  const W = 320, H = 200, pad = 12;
  const sx = (x: number) => pad + ((x - minX) / ((maxX - minX) || 1)) * (W - 2 * pad);
  const sy = (y: number) => H - pad - ((y - minY) / ((maxY - minY) || 1)) * (H - 2 * pad); // north up
  const clusters = Array.from(new Set(Object.values(busmap)));
  const colorOf = (c: string) => CLUSTER_PALETTE[Math.max(0, clusters.indexOf(c)) % CLUSTER_PALETTE.length];
  const cent: Record<string, { x: number; y: number; n: number }> = {};
  for (const b of buses) {
    const c = busmap[b.name];
    if (!c) continue;
    const e = (cent[c] ??= { x: 0, y: 0, n: 0 });
    e.x += b.x; e.y += b.y; e.n += 1;
  }
  return (
    <svg width={W} height={H} viewBox={`0 0 ${W} ${H}`} style={{ display: 'block', maxWidth: '100%' }} role="img" aria-label="Cluster map">
      {buses.map((b) => (
        <circle key={b.name} cx={sx(b.x)} cy={sy(b.y)} r={2.5} fill={colorOf(busmap[b.name])} fillOpacity={0.7} />
      ))}
      {Object.entries(cent).map(([c, e]) => (
        <circle key={c} cx={sx(e.x / e.n)} cy={sy(e.y / e.n)} r={6} fill="none" stroke={colorOf(c)} strokeWidth={2} />
      ))}
    </svg>
  );
}

export function NetworkToolsView({ operation, model, sheetsWithRows, onStatus, onApplySheets, onClusterPreview, onClusterApply, onTemporalPreview, onTemporalApply, onSetWeightingsFromSpacing, onReplaceModel, backendRuns, onSessionSync, onApplySeasonalRating }: Props) {
  // ── Snap to nearest bus ────────────────────────────────────
  const [overlaySel, setOverlaySel] = usePersistedState<string[]>('ui:forge:overlay-sel', []);
  const [bufferKm, bufferKmField] = useNumberSetting('ui:forge:buffer-km', FORGE_CONFIG.defaultBufferKm);
  const [snapReport, setSnapReport] = useState<
    { assigned: number; outside: OutsideEntry[]; noCoords: number; perSheet: Array<{ sheet: string; anchors: string[]; assigned: number }> } | null
  >(null);

  const targets = useMemo(() => buildTargets(rowsOf(model, 'buses')), [model]);
  const overlayCandidates = useMemo(
    () => sheetsWithRows.filter((sheet) => sheet !== 'buses' && sheetSnappable(rowsOf(model, sheet))),
    [model, sheetsWithRows],
  );
  const selectedOverlays = overlaySel.filter((s) => overlayCandidates.includes(s));

  const toggleOverlay = (sheet: string) =>
    setOverlaySel((prev) => (prev.includes(sheet) ? prev.filter((s) => s !== sheet) : [...prev, sheet]));

  const applySnap = async () => {
    const partial: Record<string, GridRow[]> = {};
    const outside: OutsideEntry[] = [];
    const perSheet: Array<{ sheet: string; anchors: string[]; assigned: number }> = [];
    let assigned = 0;
    let noCoords = 0;
    try {
      // The snap runs on the backend (same code as the MCP snap_to_buses tool).
      const busRows = rowsOf(model, 'buses');
      const results = await Promise.all(selectedOverlays.map((sheet) => snapRows(rowsOf(model, sheet), busRows, bufferKm)));
      selectedOverlays.forEach((sheet, i) => {
        const result = results[i];
        partial[sheet] = result.rows;
        assigned += result.assigned;
        noCoords += result.noCoords;
        outside.push(...result.outside.map((o) => ({ ...o, name: `${sheet}: ${o.name}` })));
        perSheet.push({ sheet, anchors: result.anchors, assigned: result.assigned });
      });
    } catch (error) {
      onStatus(`Snap failed: ${error instanceof Error ? error.message : 'unknown error'}`);
      return;
    }
    onApplySheets(partial);
    setSnapReport({ assigned, outside, noCoords, perSheet });
    onStatus(`Snapped ${assigned} connection${assigned === 1 ? '' : 's'} to nearest bus${outside.length ? `, ${outside.length} beyond ${bufferKm} km` : ''}.`);
  };

  // ── Reduce / cluster network ───────────────────────────────
  const busCount = rowsOf(model, 'buses').length;
  const [clusterN, setClusterN] = usePersistedState<number | null>('ui:forge:cluster-n', null);
  const [clusterMethod, setClusterMethod] = usePersistedState<'modularity' | 'kmeans' | 'hac' | 'column' | 'single'>('ui:forge:cluster-method', 'modularity');
  const [clusterHac, setClusterHac] = usePersistedState<HacOptionsValue>('ui:forge:cluster-hac', DEFAULT_HAC);
  const [clusterResolveConflicts, setClusterResolveConflicts] = usePersistedState('ui:forge:cluster-resolve-conflicts', true);
  const [clusterConflictStrategy, setClusterConflictStrategy] = usePersistedState<'mean' | 'max' | 'min' | 'zero' | 'default'>('ui:forge:cluster-conflict-strategy', 'mean');
  const [clusterBusy, setClusterBusy] = useState(false);
  const [clusterResult, setClusterResult] = useState<ClusterResult | null>(null);
  const [clusterError, setClusterError] = useState<string | null>(null);
  const needsClusterN = clusterMethod !== 'column' && clusterMethod !== 'single';
  // Aggregate-by-column: which bus column to group on.
  const busCols = busColumns(rowsOf(model, 'buses'));
  const [clusterColumn, setClusterColumn] = usePersistedState<string>('ui:forge:cluster-column', '');
  const effClusterColumn = busCols.includes(clusterColumn) ? clusterColumn : '';
  // Aggregate one-port components by carrier per merged bus (off by default).
  const [aggComponents, setAggComponents] = usePersistedState('ui:forge:agg-components', false);
  // Persisted as an array (a Set is not JSON); read as a Set at the boundary.
  const [aggSelectedIds, setAggSelectedIds] = usePersistedState<string[]>('ui:forge:agg-selected', AGGREGATABLE_COMPONENTS.map((c) => c.id));
  const aggSelected = useMemo(() => new Set(aggSelectedIds), [aggSelectedIds]);
  const toggleAggComponent = (id: string) =>
    setAggSelectedIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));

  const runClusterPreview = async () => {
    if (!onClusterPreview) return;
    if (clusterMethod === 'column' && !effClusterColumn) {
      setClusterError('Pick a bus column to group by.');
      return;
    }
    if (needsClusterN && clusterN === null) {
      setClusterError('Enter the number of target buses.');
      return;
    }
    setClusterBusy(true);
    setClusterError(null);
    setClusterResult(null);
    try {
      const aggregateComponents = aggComponents ? Array.from(aggSelected) : [];
      setClusterResult(
        await onClusterPreview({
          nClusters: clusterN ?? 1, // not read when grouping by a column or merging into one bus
          method: clusterMethod === 'column' ? 'modularity' : clusterMethod,
          resolveConflicts: clusterResolveConflicts,
          conflictStrategy: clusterConflictStrategy,
          groupByColumn: clusterMethod === 'column' ? effClusterColumn : undefined,
          aggregateComponents,
          ...(clusterMethod === 'hac' ? { hacFeatures: clusterHac.features, hacAffinity: clusterHac.affinity, hacLinkage: clusterHac.linkage } : {}),
        }),
      );
    } catch (e) {
      setClusterError(e instanceof Error ? e.message : 'Clustering failed.');
    } finally {
      setClusterBusy(false);
    }
  };

  const applyCluster = () => {
    if (!clusterResult || !onClusterApply) return;
    onClusterApply(clusterResult.model);
    onStatus(`Reduced ${clusterResult.before.buses} → ${clusterResult.after.buses} buses; working model replaced.`);
    setClusterResult(null);
  };

  if (operation === null) return null;
  return (
    operation === 'temporalCluster' ? (
      onTemporalPreview ? (
        <TemporalClusterPanel
          onTemporalPreview={onTemporalPreview}
          onTemporalApply={onTemporalApply}
          onSetWeightingsFromSpacing={onSetWeightingsFromSpacing}
          onStatus={onStatus}
        />
      ) : (
        <div className="view-empty"><p>Temporal clustering needs a live backend session.</p></div>
      )
    ) : operation === 'sliceNetwork' ? (
      onSessionSync && onReplaceModel ? (
        <SliceNetworkPanel model={model} onSessionSync={onSessionSync} onReplaceModel={onReplaceModel} onStatus={onStatus} />
      ) : (
        <div className="view-empty"><p>Slicing needs a live backend session.</p></div>
      )
    ) : operation === 'mergeNetwork' ? (
      onSessionSync && onReplaceModel ? (
        <MergeNetworkPanel runs={backendRuns ?? []} onSessionSync={onSessionSync} onReplaceModel={onReplaceModel} onStatus={onStatus} />
      ) : (
        <div className="view-empty"><p>Merging needs a live backend session.</p></div>
      )
    ) : operation === 'writeSample' ? (
      onSessionSync && onReplaceModel ? (
        <WriteSamplePanel onSessionSync={onSessionSync} onReplaceModel={onReplaceModel} onStatus={onStatus} />
      ) : (
        <div className="view-empty"><p>Writing a sample needs a live backend session.</p></div>
      )
    ) : operation === 'seasonalRating' ? (
      onApplySeasonalRating ? (
        <SeasonalRatingPanel
          model={model}
          onApplySeasonalRating={onApplySeasonalRating}
          onStatus={onStatus}
        />
      ) : (
        <div className="view-empty"><p>Seasonal line ratings need a live backend session.</p></div>
      )
    ) : operation === 'snap' ? (
      <section className="forge-section">
        <header className="forge-section-header">
          <h3>Snap to nearest bus</h3>
          <p>Connect each selected component to the nearest bus by great-circle distance. Sets <code>bus</code> (point components) or <code>bus0</code>/<code>bus1</code> (branch endpoints). Components beyond the buffer are left unchanged and reported.</p>
        </header>

        <div className="sg-setting-row">
          <label className="sg-setting-label">Target</label>
          <p className="sg-setting-hint">
            buses — <b>{targets.length}</b> of {rowsOf(model, 'buses').length} have coordinates.
            {targets.length === 0 && ' No buses carry x/y, so there is nothing to snap to.'}
          </p>
        </div>

        <div className="sg-setting-row">
          <label className="sg-setting-label">Connect</label>
          {overlayCandidates.length === 0 ? (
            <p className="sg-setting-hint">No other components carry coordinates (x/y, x0/y0, x1/y1) to snap.</p>
          ) : (
            <div className="forge-checklist">
              {overlayCandidates.map((sheet) => (
                <label key={sheet} className="forge-check">
                  <input
                    type="checkbox"
                    checked={selectedOverlays.includes(sheet)}
                    onChange={() => toggleOverlay(sheet)}
                  />
                  {sheet} ({rowsOf(model, sheet).length})
                </label>
              ))}
            </div>
          )}
        </div>

        <div className="sg-setting-row">
          <label className="sg-setting-label">Buffer (km)</label>
          <NumberDraftInput
            className="forge-number"
            min={0}
            {...bufferKmField}
          />
          <p className="sg-setting-hint">A component whose nearest bus is farther than this is left unchanged and warned.</p>
        </div>

        <div className="forge-actions">
          <button
            className="run-button"
            disabled={selectedOverlays.length === 0 || targets.length === 0}
            onClick={applySnap}
          >
            Connect to nearest
          </button>
        </div>

        {snapReport && (
          <div className="forge-report">
            <p className="forge-report-line">
              Connected <b>{snapReport.assigned}</b>
              {snapReport.outside.length > 0 && <> · <span className="forge-warn">{snapReport.outside.length} beyond buffer</span></>}
              {snapReport.noCoords > 0 && <> · {snapReport.noCoords} without coordinates</>}
            </p>
            {snapReport.outside.length > 0 && (
              <ul className="forge-outside rows-scroll">
                {snapReport.outside.map((o, i) => (
                  <li key={i}>
                    {o.name} → nearest <b>{o.nearest}</b> ({o.field}) is {o.km.toFixed(1)} km away
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}
      </section>
    ) : (
      <section className="forge-section">
        <header className="forge-section-header">
          <h3>Reduce / cluster network</h3>
          <p>Aggregate buses (and the generators, loads and lines on them) into fewer clustered buses — a smaller network that runs the same physics. Group buses by topology, coordinates, or a column like province; optionally collapse the components on each merged bus to one per carrier. Preview the reduction, then apply to replace the working model.</p>
        </header>

        <div className="sg-setting-row">
          <label className="sg-setting-label">Method</label>
          <div className="sg-btn-row">
            <button
              className={`tb-btn sg-solver-btn${clusterMethod === 'modularity' ? '' : ' tb-btn--muted'}`}
              onClick={() => setClusterMethod('modularity')}
            >
              Modularity
            </button>
            <button
              className={`tb-btn sg-solver-btn${clusterMethod === 'kmeans' ? '' : ' tb-btn--muted'}`}
              onClick={() => setClusterMethod('kmeans')}
            >
              k-means (spatial)
            </button>
            <button
              className={`tb-btn sg-solver-btn${clusterMethod === 'hac' ? '' : ' tb-btn--muted'}`}
              onClick={() => setClusterMethod('hac')}
            >
              Hierarchical (HAC)
            </button>
            <button
              className={`tb-btn sg-solver-btn${clusterMethod === 'column' ? '' : ' tb-btn--muted'}`}
              onClick={() => setClusterMethod('column')}
            >
              By column
            </button>
            <button
              className={`tb-btn sg-solver-btn${clusterMethod === 'single' ? '' : ' tb-btn--muted'}`}
              // Single-node is maximal simplification — default component
              // aggregation on so loads (and generators by carrier) collapse too.
              onClick={() => { setClusterMethod('single'); setAggComponents(true); }}
            >
              Single node
            </button>
          </div>
          <p className="sg-setting-hint">
            {clusterMethod === 'modularity'
              ? 'Groups electrically-connected regions by network topology — no coordinates needed.'
              : clusterMethod === 'kmeans'
                ? 'Groups geographically-near buses — needs bus x/y and scikit-learn on the server.'
                : clusterMethod === 'hac'
                  ? 'Merges the buses closest in a feature space (default x/y) bottom-up; pick the features, metric and linkage below.'
                : clusterMethod === 'single'
                  ? 'Collapses the entire network onto one bus. Always reaches a single node — even when Modularity or k-means can’t.'
                  : 'Merges buses that share a value in the chosen column (e.g. province, country). Blank-valued buses stay on their own.'}
          </p>
        </div>

        {clusterMethod === 'hac' && <HacOptions busRows={rowsOf(model, 'buses')} value={clusterHac} onChange={setClusterHac} />}

        {clusterMethod === 'column' ? (
          <div className="sg-setting-row">
            <label className="sg-setting-label" htmlFor="forge-cluster-column">Group buses by</label>
            <select
              id="forge-cluster-column"
              className="forge-select"
              value={effClusterColumn}
              onChange={(e) => setClusterColumn(e.target.value)}
              disabled={busCols.length === 0}
            >
              <option value="">{busCols.length === 0 ? 'No bus columns available' : 'Choose'}</option>
              {busCols.map((c) => (
                <option key={c} value={c}>{c}</option>
              ))}
            </select>
            <p className="sg-setting-hint">Buses sharing the same {effClusterColumn || 'column'} value merge into one.</p>
          </div>
        ) : clusterMethod === 'single' ? (
          <div className="sg-setting-row">
            <label className="sg-setting-label">Target buses</label>
            <p className="sg-setting-hint" style={{ marginTop: 4 }}>
              {busCount} bus{busCount === 1 ? '' : 'es'} now → <b>1 bus</b>. Nothing to pick — every bus merges into one.
            </p>
          </div>
        ) : (
          <div className="sg-setting-row">
            <label className="sg-setting-label">Target buses</label>
            <NumberDraftInput
              className="forge-number"
              min={1}
              max={Math.max(1, busCount - 1)}
              integer
              value={clusterN}
              aria-label="Target buses"
              onCommit={setClusterN}
            />
            <p className="sg-setting-hint">{busCount} bus{busCount === 1 ? '' : 'es'} now → reduce to this many clusters.</p>
          </div>
        )}

        <div className="sg-setting-row">
          <label className="sg-setting-label">Components</label>
          <label style={{ display: 'inline-flex', gap: 6, alignItems: 'center' }}>
            <input
              type="checkbox"
              checked={aggComponents}
              onChange={(e) => setAggComponents(e.target.checked)}
            />
            Aggregate components by carrier
          </label>
          <p className="sg-setting-hint">
            {aggComponents
              ? clusterMethod === 'single'
                ? 'On the single bus, collapse the selected components to one row per carrier — e.g. all loads merge into a single load (demand summed), generators into one per carrier (capacities summed, costs capacity-weighted). Links: parallel transmission links (e.g. DC) between the same pair of buses merge into one corridor — capacity summed, loss (efficiency) capacity-weighted; conversion links are never touched.'
                : 'On each merged bus, collapse the selected components so there is one row per carrier (capacities summed, costs capacity-weighted). Links: parallel transmission links (e.g. DC) between the same pair of merged buses merge into one corridor — capacity summed, loss (efficiency) capacity-weighted; conversion links are never touched.'
              : 'Leave components as individual rows, just reassigned to their merged bus (default).'}
          </p>
          {aggComponents && (
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: '4px 16px', marginTop: 6 }}>
              {AGGREGATABLE_COMPONENTS.map((c) => (
                <label key={c.id} style={{ display: 'inline-flex', gap: 6, alignItems: 'center' }}>
                  <input
                    type="checkbox"
                    checked={aggSelected.has(c.id)}
                    onChange={() => toggleAggComponent(c.id)}
                  />
                  {c.label}
                </label>
              ))}
            </div>
          )}
        </div>

        <div className="sg-setting-row">
          <label className="sg-setting-label">Attribute conflicts</label>
          <label style={{ display: 'inline-flex', gap: 6, alignItems: 'center' }}>
            <input
              type="checkbox"
              checked={clusterResolveConflicts}
              onChange={(e) => setClusterResolveConflicts(e.target.checked)}
            />
            Merge conflicting attributes (keep most common)
          </label>
          <p className="sg-setting-hint">
            {clusterResolveConflicts
              ? 'When buses in a cluster disagree, text attributes (carrier, unit) keep the most common value; numeric attributes (e.g. voltage setpoint) use the rule below.'
              : 'Fail the reduction if buses in a cluster disagree on any attribute.'}
          </p>
        </div>

        {clusterResolveConflicts && (
          <div className="sg-setting-row">
            <label className="sg-setting-label" htmlFor="forge-conflict-strategy">Numeric conflicts →</label>
            <select
              id="forge-conflict-strategy"
              className="forge-select"
              value={clusterConflictStrategy}
              onChange={(e) => setClusterConflictStrategy(e.target.value as typeof clusterConflictStrategy)}
            >
              <option value="mean">Mean of the cluster</option>
              <option value="max">Maximum</option>
              <option value="min">Minimum</option>
              <option value="zero">Zero</option>
              <option value="default">Attribute default</option>
            </select>
            <p className="sg-setting-hint">How to merge a numeric attribute whose values differ across the cluster.</p>
          </div>
        )}

        <div className="forge-actions">
          <button
            className="run-button"
            disabled={busCount < 2 || clusterBusy || !onClusterPreview || (clusterMethod === 'column' && !effClusterColumn) || (needsClusterN && clusterN === null)}
            onClick={runClusterPreview}
          >
            {clusterBusy ? 'Reducing…' : 'Preview reduction'}
          </button>
          {busCount < 2 && <span className="sg-setting-hint">Need at least 2 buses to cluster.</span>}
          {busCount >= 2 && clusterMethod === 'column' && !effClusterColumn && (
            <span className="sg-setting-hint">{busCols.length === 0 ? 'Add a column to the buses sheet to group by.' : 'Choose the column to group by.'}</span>
          )}
          {busCount >= 2 && needsClusterN && clusterN === null && <span className="sg-setting-hint">Enter the number of target buses.</span>}
        </div>

        {clusterError && <p className="forge-status" style={{ color: 'var(--danger, #dc2626)' }}>{clusterError}</p>}

        {clusterResult && (
          <div className="forge-report">
            <p className="forge-report-line">
              Reduced <b>{clusterResult.before.buses} → {clusterResult.after.buses}</b> buses
              {' · '}lines {clusterResult.before.lines} → {clusterResult.after.lines}
              {' · '}links {clusterResult.before.links} → {clusterResult.after.links}
              {' · '}generators {clusterResult.before.generators} → {clusterResult.after.generators}
              {' · '}storage {clusterResult.before.storageUnits} → {clusterResult.after.storageUnits}
              {' · '}loads {clusterResult.before.loads} → {clusterResult.after.loads}
              <span style={{ color: 'var(--muted)', marginLeft: 6 }}>({clusterResult.method})</span>
            </p>
            {clusterResult.aggregatedComponents && clusterResult.aggregatedComponents.length > 0 && (
              <p className="forge-report-line" style={{ color: 'var(--muted)' }}>
                Aggregated by carrier: <b>{clusterResult.aggregatedComponents.join(', ')}</b>.
              </p>
            )}
            {clusterResult.resolvedConflicts && clusterResult.resolvedConflicts.length > 0 && (
              <p className="forge-report-line" style={{ color: 'var(--muted)' }}>
                Merged conflicting attribute{clusterResult.resolvedConflicts.length === 1 ? '' : 's'} by most-common value: <b>{clusterResult.resolvedConflicts.join(', ')}</b>.
              </p>
            )}
            <ClusterScatter model={model} busmap={clusterResult.busmap} />
            <div className="forge-actions">
              <button className="run-button" disabled={!onClusterApply} onClick={applyCluster}>
                Apply — replace model
              </button>
              <span className="sg-setting-hint">Replaces the working model with the reduced network. Re-run to add it to History.</span>
            </div>
          </div>
        )}
      </section>
    )
  );
}
