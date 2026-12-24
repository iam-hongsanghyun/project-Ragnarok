import { useCallback } from 'react';
import { DEFAULT_SESSION_ID, putStaticModel } from 'app/session/api/session';
import type { ModelLoad } from 'app/session/useModelLoad';
import type { WorkingModel } from 'app/session/useWorkingModel';
import type { WorkbookFragment } from 'app/workbook/mergeFragment';
import type { ImportedFragments } from 'tools/data/useImportedFragments';
import type { ShownRun } from 'results/analytics/useShownRun';
import type { RunControls } from 'run/scenarios/useRunControls';
import { API_BASE } from 'app/constants';
import { WorkbookModel } from 'app/types';
import { useToast } from 'app/components/Toast';
import { forgeQueryApply, forgeQueryPreview } from './api/forge';
import { postSeasonalRating } from 'network/line_rating/api/seasonalRating';
import { postTemporalCluster, TemporalOptions, TemporalResult } from 'model/time/api/temporal';
import type { LogMode, QueryEditRequest } from './logic/queryEdit';
import type { ClusterResult } from './logic/transforms';

/** The Forge actions that change the working model on the server and bring the result back. */
export function useForgeActions({
  workingModel, runControls, shownRun, modelLoad, importedFragments,
}: {
  workingModel: WorkingModel;
  runControls: RunControls;
  shownRun: ShownRun;
  modelLoad: ModelLoad;
  importedFragments: ImportedFragments;
}) {
  const { showToast } = useToast();
  const { model, prepareModelForBackend } = workingModel;
  const { snapshotWeight } = runControls;
  const { setActiveRunName } = shownRun;
  const { resetForNewModel, reloadSessionModel, refreshStaticFromSession } = modelLoad;
  const { handleApplyImportedFragment } = importedFragments;

  // Forge → network clustering. Sync the working model to the session (same as a
  // run — the browser holds only static sheets, the backend keeps the series),
  // then ask the backend to reduce it. Returns the reduced model for preview.
  const handleClusterPreview = useCallback(
    async (opts: {
      nClusters: number;
      method: string;
      resolveConflicts: boolean;
      conflictStrategy: string;
      groupByColumn?: string;
      aggregateComponents?: string[];
      hacFeatures?: string[];
      hacAffinity?: string;
      hacLinkage?: string;
    }): Promise<ClusterResult> => {
      await putStaticModel(prepareModelForBackend(model));
      const resp = await fetch(`${API_BASE}/api/transform/cluster`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          sessionId: DEFAULT_SESSION_ID,
          nClusters: opts.nClusters,
          method: opts.method,
          resolveConflicts: opts.resolveConflicts,
          conflictStrategy: opts.conflictStrategy,
          groupByColumn: opts.groupByColumn ?? null,
          aggregateComponents: opts.aggregateComponents ?? [],
          ...(opts.method === 'hac' ? { hacFeatures: opts.hacFeatures, hacAffinity: opts.hacAffinity, hacLinkage: opts.hacLinkage } : {}),
        }),
      });
      if (!resp.ok) {
        throw new Error((await resp.text()) || `Clustering failed (HTTP ${resp.status})`);
      }
      return (await resp.json()) as ClusterResult;
    },
    [model, prepareModelForBackend],
  );

  // Apply a previewed clustering: the reduced topology becomes the new working
  // model (it's a different network, so a full replace, not a sheet merge).
  const handleClusterApply = useCallback(
    (clustered: WorkbookModel) => {
      resetForNewModel(clustered);
      setActiveRunName(null);
      showToast('Network reduced — clustered model loaded into the editor', 'success');
    },
    [resetForNewModel, showToast, setActiveRunName],
  );

  // Forge → temporal clustering (P35). Same flow as network clustering: sync the
  // working model to the session, reduce it there, preview, then replace on apply.
  const handleTemporalPreview = useCallback(
    async (opts: TemporalOptions): Promise<TemporalResult> => {
      await putStaticModel(prepareModelForBackend(model));
      return postTemporalCluster(opts);
    },
    [model, prepareModelForBackend],
  );

  const handleTemporalApply = useCallback(
    (reduced: WorkbookModel) => {
      resetForNewModel(reduced);
      setActiveRunName(null);
      showToast('Time axis reduced — clustered model loaded into the editor', 'success');
    },
    [resetForNewModel, showToast, setActiveRunName],
  );

  // Forge → set a carrier's total capacity to a target. Sync the working model
  // to the session (same as a run), ask the backend to redistribute the target
  // across the carrier's generators, then replace the working model with the
  // returned one.
  const handleScaleCarrierCapacity = useCallback(
    async (opts: {
      carrier: string;
      targetMw: number;
      method: 'proportional' | 'equal' | 'custom';
      mode: 'cap' | 'fix';
      shares?: Record<string, number>;
    }) => {
      await putStaticModel(prepareModelForBackend(model));
      const resp = await fetch(`${API_BASE}/api/transform/scale-carrier-capacity`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          sessionId: DEFAULT_SESSION_ID,
          carrier: opts.carrier,
          targetMw: opts.targetMw,
          method: opts.method,
          mode: opts.mode,
          shares: opts.shares ?? null,
        }),
      });
      if (!resp.ok) {
        throw new Error((await resp.text()) || `Capacity adjustment failed (HTTP ${resp.status})`);
      }
      const result = await resp.json();
      resetForNewModel(result.model as WorkbookModel);
      setActiveRunName(null);
      showToast(`Carrier capacity updated — ${opts.carrier} set to ${opts.targetMw} MW`, 'success');
      return result;
    },
    [model, prepareModelForBackend, resetForNewModel, showToast, setActiveRunName],
  );

  // Forge → Query & edit. Sync the browser's static edits to the session first
  // (server-side joins/filters read the full model there), then run the query.
  const handleQueryEditPreview = useCallback(
    async (req: QueryEditRequest) => {
      await putStaticModel(prepareModelForBackend(model));
      return forgeQueryPreview(req);
    },
    [model, prepareModelForBackend],
  );
  const handleQueryEditApply = useCallback(
    async (req: QueryEditRequest) => {
      await putStaticModel(prepareModelForBackend(model));
      const result = await forgeQueryApply(req);
      // The edit is written SERVER-SIDE (patch_sheet / transform_series), so
      // reload the model FROM the session — never push the stale browser model
      // back (that would clobber the edit). refreshStaticFromSession also relearns the
      // series counts for the temporal path.
      await refreshStaticFromSession();
      return result;
    },
    [model, prepareModelForBackend, refreshStaticFromSession],
  );

  // Forge → T1(a) snapshot-window retarget. Sync static edits, retarget on the
  // server (regenerates snapshots + reindexes all temporal sheets), then reload.
  const handleRetargetSnapshots = useCallback(
    async (opts: { start: string; end: string; stepHours: number; fill: string }) => {
      await putStaticModel(prepareModelForBackend(model));
      const resp = await fetch(`${API_BASE}/api/session/snapshots/retarget`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ sessionId: DEFAULT_SESSION_ID, ...opts }),
      });
      if (!resp.ok) throw new Error((await resp.text()) || `Retarget failed (HTTP ${resp.status})`);
      const data = await resp.json();
      await reloadSessionModel();
      showToast(`Snapshots retargeted to ${data.snapshots} steps`, 'success');
      return data as { snapshots: number; retargeted: string[] };
    },
    [model, prepareModelForBackend, reloadSessionModel, showToast],
  );

  // Forge → T1(b) multi-year forecast (grow demand + re-date to a future year).
  const handleForecastSnapshots = useCallback(
    async (opts: { fromYear: number; toYear: number; growthPct: number; method: string; mode: LogMode }) => {
      await putStaticModel(prepareModelForBackend(model));
      const resp = await fetch(`${API_BASE}/api/session/snapshots/forecast`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ sessionId: DEFAULT_SESSION_ID, ...opts }),
      });
      if (!resp.ok) throw new Error((await resp.text()) || `Forecast failed (HTTP ${resp.status})`);
      const data = await resp.json();
      await reloadSessionModel();
      showToast(`Projected to ${opts.toYear} (demand ×${data.growthFactor})`, 'success');
      return data as { fromYear: number; toYear: number; growthFactor: number; grown: string[]; note?: string };
    },
    [model, prepareModelForBackend, reloadSessionModel, showToast],
  );

  // Forge → I3 driver-based demand forecast (evolve the demand SHAPE from
  // population/GDP/electrification drivers, not just its level).
  const handleDriverForecast = useCallback(
    async (opts: {
      fromYear: number; toYear: number; popGrowthPct: number; gdpGrowthPct: number;
      gdpElasticity: number; heatAddedGWh: number; evAddedGWh: number; mode: LogMode;
    }) => {
      await putStaticModel(prepareModelForBackend(model));
      const resp = await fetch(`${API_BASE}/api/session/snapshots/driver-forecast`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ sessionId: DEFAULT_SESSION_ID, snapshotWeight, ...opts }),
      });
      if (!resp.ok) throw new Error((await resp.text()) || `Driver forecast failed (HTTP ${resp.status})`);
      const data = await resp.json();
      await reloadSessionModel();
      showToast(`Demand evolved to ${opts.toYear} (macro ×${data.macroFactor})`, 'success');
      return data as { fromYear: number; toYear: number; snapshots: number; macroFactor: number; heatAddedMwh: number; evAddedMwh: number };
    },
    [model, prepareModelForBackend, reloadSessionModel, showToast, snapshotWeight],
  );

  // Forge → M4 EV-fleet demand reshaping (home overnight / work daytime).
  const handleEvDemand = useCallback(
    async (opts: { fleetSize: number; kwhPerVehicleDay: number; homeChargingShare: number; mode: LogMode }) => {
      await putStaticModel(prepareModelForBackend(model));
      const resp = await fetch(`${API_BASE}/api/session/snapshots/ev-demand`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ sessionId: DEFAULT_SESSION_ID, snapshotWeight, ...opts }),
      });
      if (!resp.ok) throw new Error((await resp.text()) || `EV demand failed (HTTP ${resp.status})`);
      const data = await resp.json();
      await refreshStaticFromSession();
      showToast(`EV fleet added ${Math.round(data.addedMwh).toLocaleString()} MWh of charging load`, 'success');
      return data as { rows: number; addedMwh: number; homeMwh: number; workMwh: number };
    },
    [model, prepareModelForBackend, refreshStaticFromSession, showToast, snapshotWeight],
  );

  // Forge session-side transforms (slice, merge, written sample) return a whole model: a full replace, like clustering.
  const handleReplaceModel = useCallback(
    (next: WorkbookModel, message: string) => {
      resetForNewModel(next);
      setActiveRunName(null);
      showToast(message, 'success');
    },
    [resetForNewModel, showToast, setActiveRunName],
  );

  // Forge → attach Open-Meteo renewable profiles to the existing fleet by
  // coordinate. Sync static sheets first (the backend resolves each generator's
  // x/y from the session model), call the transform, and merge the returned
  // generators-p_max_pu via the same fragment path the importers use.
  // Forge → I4 hydro inflow: GloFAS discharge-shaped storage_units-inflow.
  const handleAttachHydroInflow = useCallback(
    async (opts: { dateFrom: string; dateTo: string; targetCapacityFactor: number; utcOffset: number; hydroCarriers?: string[] }) => {
      await putStaticModel(prepareModelForBackend(model));
      const resp = await fetch(`${API_BASE}/api/transform/hydro-inflow`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ sessionId: DEFAULT_SESSION_ID, ...opts }),
      });
      if (!resp.ok) throw new Error((await resp.text()) || `Hydro inflow failed (HTTP ${resp.status})`);
      const data = await resp.json();
      handleApplyImportedFragment(
        { sheets: data.sheets ?? {}, snapshots: data.snapshots ?? undefined } as WorkbookFragment,
        'Hydro inflow (GloFAS)', 'working model',
      );
      return data as { attached: string[]; skipped: string[]; sites: number; notes: string[] };
    },
    [model, prepareModelForBackend, handleApplyImportedFragment],
  );

  // Forge → seasonal line ratings (PyPSA Lines.apply_seasonal_rating). The backend
  // returns the model with `lines-s_max_pu` written; only that series sheet is merged
  // back so the editor keeps its own edits (s_nom is untouched).
  const handleApplySeasonalRating = useCallback(
    async (opts: { ratings: Record<string, { summer: number; winter: number }>; summerMonths: number[]; compose: boolean }) => {
      await putStaticModel(prepareModelForBackend(model));
      const data = await postSeasonalRating(opts.ratings, opts.summerMonths, opts.compose);
      handleApplyImportedFragment(
        { sheets: { 'lines-s_max_pu': data.model['lines-s_max_pu'] ?? [] } } as WorkbookFragment,
        'Seasonal line ratings', 'working model',
      );
      return { lines: data.lines, summerMonths: data.summerMonths, compose: data.compose, snapshots: data.snapshots };
    },
    [model, prepareModelForBackend, handleApplyImportedFragment],
  );

  const handleAttachRenewableProfiles = useCallback(
    async (opts: { dateFrom: string; dateTo: string; performanceRatio: number; source: string; utcOffset?: number; solarCarriers?: string[]; windCarriers?: string[] }) => {
      await putStaticModel(prepareModelForBackend(model));
      const resp = await fetch(`${API_BASE}/api/transform/renewable-profiles`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          sessionId: DEFAULT_SESSION_ID,
          dateFrom: opts.dateFrom,
          dateTo: opts.dateTo,
          performanceRatio: opts.performanceRatio,
          source: opts.source,
          utcOffset: opts.utcOffset ?? 0,
          solarCarriers: opts.solarCarriers ?? null,
          windCarriers: opts.windCarriers ?? null,
        }),
      });
      if (!resp.ok) {
        throw new Error((await resp.text()) || `Attaching profiles failed (HTTP ${resp.status})`);
      }
      const data = await resp.json();
      handleApplyImportedFragment(
        { sheets: data.sheets ?? {}, snapshots: data.snapshots ?? undefined } as WorkbookFragment,
        'Open-Meteo renewable profiles',
        'the existing fleet',
      );
      return {
        attached: (data.attached ?? []) as string[],
        skipped: (data.skipped ?? []) as string[],
        sites: (data.sites ?? 0) as number,
      };
    },
    [model, prepareModelForBackend, handleApplyImportedFragment],
  );

  return {
    handleClusterPreview, handleClusterApply, handleTemporalPreview, handleTemporalApply, handleScaleCarrierCapacity, handleQueryEditPreview,
    handleQueryEditApply, handleRetargetSnapshots, handleForecastSnapshots, handleDriverForecast, handleEvDemand, handleReplaceModel,
    handleAttachHydroInflow, handleApplySeasonalRating, handleAttachRenewableProfiles,
  };
}
