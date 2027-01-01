import { useCallback } from 'react';
import { DEFAULT_SESSION_ID, putStaticModel } from 'app/session/api/session';
import type { ModelLoad } from 'app/session/useModelLoad';
import type { WorkingModel } from 'app/session/useWorkingModel';
import { use } from 'app/register/register';
import type { ShownRun } from 'app/runs/useShownRun';
import type { RunControls } from 'app/run_settings/useRunControls';
import type { Scenarios } from 'app/run_settings/useScenarios';
import { API_BASE } from 'app/constants';
import { GridRow } from 'app/types';
import { useToast } from 'app/components/Toast';
import { resampleOffset, workbookResolution } from 'app/workbook/resolution';

const postTemporalCluster = use('time.postTemporalCluster');

/** Visible changes to the workbook's time axis and storage flags that a run asks for. */
export function useTimeAxisActions({
  workingModel, runControls, scenarios, shownRun, modelLoad,
}: {
  workingModel: WorkingModel;
  runControls: RunControls;
  scenarios: Scenarios;
  shownRun: ShownRun;
  modelLoad: ModelLoad;
}) {
  const { showToast } = useToast();
  const { model, setModel, requestStaticResync, prepareModelForBackend } = workingModel;
  const { setMaxSnapshots, snapshotStart, snapshotEnd, setSnapshotEnd } = runControls;
  const { setScenarioCatalog } = scenarios;
  const { setActiveRunName } = shownRun;
  const { resetForNewModel, refreshStaticFromSession } = modelLoad;

  // Run dialog / Settings → Window "resolution": a VISIBLE transform of the workbook, not a run-time stride. It calls the
  // same temporal resample as Model → Time → Temporal clustering, which writes the reduced snapshots, the weightings and the block-mean
  // series into the working model (the user sees them in the sheets).
  const handleApplyResolution = useCallback(
    async (hours: number) => {
      const current = workbookResolution(model.snapshots);
      if (current.mismatch) {
        showToast(`The timestamps are ${current.spacingHours}h apart but the weighting is ${current.weightingHours}h: set the weightings from the timestamp spacing first.`, 'error');
        return;
      }
      if (hours === current.weightingHours) return;
      if (hours < current.weightingHours) {
        showToast(`The workbook is already at ${current.weightingHours}h; resampling can only coarsen it. Rebuild or reload the finer data first.`, 'error');
        return;
      }
      try {
        await putStaticModel(prepareModelForBackend(model));
        const reduced = await postTemporalCluster({ method: 'resample', offset: resampleOffset(hours) });
        resetForNewModel(reduced.model);
        setActiveRunName(null);
        showToast(`Resampled to ${hours}h: ${reduced.before.snapshots} → ${reduced.after.snapshots} snapshots, weights ${hours}h written into the workbook`, 'success');
      } catch (e) {
        showToast(e instanceof Error ? e.message : 'Resample failed', 'error');
      }
    },
    [model, prepareModelForBackend, resetForNewModel, showToast, setActiveRunName],
  );

  // Visible action: fill objective / stores / generators of the snapshots sheet from the timestamp spacing.
  const handleSetWeightingsFromSpacing = useCallback(
    async () => {
      try {
        await putStaticModel(prepareModelForBackend(model));
        const resp = await fetch(`${API_BASE}/api/model/set-weightings-from-spacing`, {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ sessionId: DEFAULT_SESSION_ID }),
        });
        if (!resp.ok) throw new Error(((await resp.json().catch(() => ({}))) as { detail?: string }).detail || `Set weightings failed (HTTP ${resp.status})`);
        const report = await resp.json() as { changed: number; rows: number; medianSpacingHours: number | null };
        await refreshStaticFromSession();
        showToast(`Snapshot weightings set from the timestamps: ${report.changed} of ${report.rows} rows changed (median ${report.medianSpacingHours ?? '?'}h)`, 'success');
      } catch (e) {
        showToast(e instanceof Error ? e.message : 'Set weightings failed', 'error');
      }
    },
    [model, prepareModelForBackend, refreshStaticFromSession, showToast],
  );

  // Rolling horizon refuses cyclic storage; this visible step writes the flags (cyclic_state_of_charge / e_cyclic = false).
  const handleMakeNonCyclic = useCallback(
    async () => {
      try {
        await putStaticModel(prepareModelForBackend(model));
        const resp = await fetch(`${API_BASE}/api/model/make-noncyclic`, {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ sessionId: DEFAULT_SESSION_ID }),
        });
        if (!resp.ok) throw new Error(((await resp.json().catch(() => ({}))) as { detail?: string }).detail || `Make non-cyclic failed (HTTP ${resp.status})`);
        const out = await resp.json() as { changed: unknown[] };
        await refreshStaticFromSession();
        showToast(out.changed.length ? `${out.changed.length} cyclic storage flag(s) set to false` : 'No cyclic storage in the model', 'success');
      } catch (e) {
        showToast(e instanceof Error ? e.message : 'Make non-cyclic failed', 'error');
      }
    },
    [model, prepareModelForBackend, refreshStaticFromSession, showToast],
  );

  /** Build: replace the time axis of the model with a generated one. */
  const handleGenerateSnapshots = (labels: string[], weightHours?: number) => {
    // Replace the axis wholesale — the builder has already confirmed
    // the discard, and a merged axis would misalign every profile.
    // With `weightHours` the weightings are written into the sheet's
    // objective / stores / generators columns (visible, PyPSA's own).
    setModel((prev) => ({
      ...prev,
      snapshots: labels.map((snapshot): GridRow => (
        weightHours && weightHours > 0
          ? { snapshot, objective: weightHours, stores: weightHours, generators: weightHours }
          : { snapshot }
      )),
    }));
    // Widen the run window to the axis just generated when it was
    // covering everything beforehand. Loading a model already does
    // this; the builder did not, so generating 3 snapshots into an
    // empty project left the window at 0→1 and the run solved one
    // hour of a three-hour model — a wrong answer with nothing on
    // screen to explain it. A window the user has deliberately
    // narrowed is left alone.
    const wasFullWindow = snapshotStart === 0 && snapshotEnd >= Math.max(1, model.snapshots.length);
    if (labels.length > 0) {
      setMaxSnapshots(labels.length);
      if (wasFullWindow) {
        setSnapshotEnd(labels.length);
        // The active scenario carries its own window and is re-applied
        // on every load, so leaving its stale end behind would collapse
        // the window back to one hour the next time the project opens.
        setScenarioCatalog((current) => ({
          ...current,
          scenarios: current.scenarios.map((scenario) => (
            scenario.id === current.activeScenarioId
              && scenario.snapshotStart === 0
              && scenario.snapshotEnd !== null
              && scenario.snapshotEnd >= Math.max(1, model.snapshots.length)
              ? { ...scenario, snapshotEnd: labels.length }
              : scenario
          )),
        }));
      }
    }
    requestStaticResync();
  };

  return {
    handleApplyResolution, handleSetWeightingsFromSpacing, handleMakeNonCyclic, handleGenerateSnapshots,
  };
}
