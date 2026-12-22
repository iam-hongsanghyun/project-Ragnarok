import { useCallback, useState } from 'react';
import { DEFAULT_SESSION_ID, putStaticModel } from 'features/core/session/api/session';
import type { WorkingModel } from 'features/core/session/useWorkingModel';
import type { AppSettings } from 'features/core/settings/logic/types';
import { generatorCarriers, sameConstraintSet, unresolvedCarrierConstraints } from 'features/modules/constraints/logic/custom';
import { dslToSpecs, parseConstraintDsl } from 'features/modules/constraints/logic/dsl';
import type { ShownRun } from 'features/results/useShownRun';
import { exportAndDownloadLp } from 'features/run/options/api/optimise';
import { buildRunPayload } from 'features/run/scenarios/logic/buildRunPayload';
import type { RunControls } from 'features/run/scenarios/useRunControls';
import type { Scenarios } from 'features/run/scenarios/useScenarios';
import { API_BASE } from 'lib/constants';
import { ConstraintSpec, ScenarioPreset } from 'lib/types';
import { useToast } from 'shared/components/Toast';
import type { RunQueue } from './useRunQueue';

/** Starts work from the live settings: a run, a batch of scenarios, a validation, an LP file. */
export function useRunSubmit({
  workingModel, runControls, scenarios, shownRun, runQueue, settings, setStatus, setRunDialogOpen,
}: {
  workingModel: WorkingModel;
  runControls: RunControls;
  scenarios: Scenarios;
  shownRun: ShownRun;
  runQueue: RunQueue;
  settings: AppSettings;
  setStatus: (status: string) => void;
  setRunDialogOpen: (open: boolean) => void;
}) {
  const { showToast } = useToast();
  const { model, setModel, modelPushRef, prepareModelForBackend } = workingModel;
  const { snapshotStart, snapshotEnd, constraints, dryRun, customDsl, captureCurrentScenario } = runControls;
  const { scenarioCatalog, activeScenario, filename } = scenarios;
  const { setValidateResult } = shownRun;
  const { queueCpuCount, refreshQueue, handleSetQueueConcurrency } = runQueue;

  // The `{scenario, options}` an export carries — built by the SAME pure builder
  // a run uses, from a snapshot of the live controls. The exported workbook's
  // RAGNAROK_Constraints / _Settings / _RunState sheets are written from these,
  // and a re-import reads the run window back out of `options`, so an export
  // that omits them re-opens with no constraints and a 0-snapshot window.
  const buildExportBody = useCallback(() => buildRunPayload(
    captureCurrentScenario(),
    {
      scenarioLabel: activeScenario?.label ?? null,
      filename,
      dateFormat: settings.dateFormat,
      solverThreads: settings.solverThreads,
      solverType: settings.solverType,
      solveAcceptance: settings.solveAcceptance,
      objectiveAutoScale: settings.objectiveAutoScale,
      advancedSolve: settings.advancedSolve,
      backend: settings.backend,
      currencySymbol: settings.currencySymbol,
    },
    dslToSpecs(customDsl),
  ), [captureCurrentScenario, customDsl, activeScenario, filename, settings]);

  // Run a batch of scenarios: set the queue concurrency (1 = in order, N =
  // parallel), sync the model once, then enqueue one run per scenario — each
  // with its own settings + model overrides baked into the payload. The queue
  // does the ordering/parallelism; results land in History → Analytics.
  const [batchBusy, setBatchBusy] = useState(false);
  const handleRunBatch = useCallback(async (ids: string[], mode: 'sequential' | 'parallel', concurrency: number) => {
    const presets = ids
      .map((id) => scenarioCatalog.scenarios.find((s) => s.id === id))
      .filter((s): s is ScenarioPreset => !!s);
    if (presets.length === 0) return;
    // A scenario run takes its constraints from each SAVED preset, never from
    // the live table — so edits made in Market & Policy that were not saved back
    // into the active scenario would be dropped without a trace (the run's
    // narrative would simply not mention them). Refuse rather than solve a
    // scenario the user did not configure. The DSL box IS read live below, which
    // makes the silent half of this even easier to miss.
    // Scoped to a batch that actually CONTAINS the active scenario. The run bar
    // runs the selected rows (or all of them when nothing is selected), so
    // guarding on the active scenario unconditionally blocked the whole batch over
    // unsaved edits belonging to a scenario that was not even being run — and
    // nothing queued.
    const activeInBatch = !!activeScenario && presets.some((p) => p.id === activeScenario.id);
    if (activeInBatch && !sameConstraintSet(constraints, activeScenario!.constraints)) {
      showToast(
        `Run blocked — the constraints table has edits that are not saved into scenario “${activeScenario!.label}”, `
        + 'and a scenario run uses each scenario\'s SAVED constraints. Click “Update scenario from current” in '
        + 'Settings → Scenarios to save them, or use the top-bar Run button to run the live settings.',
        'error',
      );
      return;
    }
    setBatchBusy(true);
    try {
      // Custom-DSL constraints are shared across all scenarios (per-model).
      const constraintSpecs = parseConstraintDsl(customDsl)
        .map((line) => line.spec).filter((s): s is ConstraintSpec => !!s);
      const modelForRun = prepareModelForBackend(model);
      setModel(modelForRun);
      await putStaticModel(modelForRun);
      const requestedConcurrency = mode === 'sequential' ? 1 : Math.max(2, concurrency);
      // The server clamps to the CPU count — report what it APPLIED, not what we
      // asked for, so the status line cannot promise a parallelism that is not
      // running.
      const appliedConcurrency = await handleSetQueueConcurrency(requestedConcurrency);
      const slots = appliedConcurrency ?? requestedConcurrency;
      // An EXPLICIT solver-thread count is handed to every solve verbatim
      // (`_resolve_cores` only splits the machine when threads are Auto/0). Run N
      // of those at once and the batch oversubscribes the CPU and thrashes — often
      // slower than running in order. Warn; do not silently override the setting.
      if (slots > 1 && settings.solverThreads > 0 && slots * settings.solverThreads > queueCpuCount) {
        showToast(
          `${slots} parallel solves × ${settings.solverThreads} solver threads = `
          + `${slots * settings.solverThreads} threads on ${queueCpuCount} cores. `
          + 'Set solver threads to Auto in Settings so each solve gets an equal share, '
          + 'or lower the parallelism.',
          'error',
        );
      }
      const uiBase = {
        filename, dateFormat: settings.dateFormat,
        solverThreads: settings.solverThreads, solverType: settings.solverType,
        solveAcceptance: settings.solveAcceptance, objectiveAutoScale: settings.objectiveAutoScale,
        advancedSolve: settings.advancedSolve,
        backend: settings.backend,
        currencySymbol: settings.currencySymbol,
      };
      // Ensure every run in the batch gets a DISTINCT run name. The run name is
      // derived from runLabel + a 1-second timestamp, so two scenarios that share
      // a label (nothing enforces uniqueness) would derive the same name and, run
      // in parallel, could clobber each other's History entry. Disambiguate any
      // duplicate labels here (the backend also atomically reserves the name).
      const seenLabels = new Map<string, number>();
      const runLabelFor = (label: string): string => {
        const n = (seenLabels.get(label) ?? 0) + 1;
        seenLabels.set(label, n);
        return n === 1 ? label : `${label} #${n}`;
      };
      let queued = 0;
      for (const preset of presets) {
        const { scenario, options } = buildRunPayload(preset, { ...uiBase, scenarioLabel: preset.label }, constraintSpecs);
        // runLabel leads the run-name derivation, so a distinct runLabel per run
        // gives distinct History entries.
        options.runLabel = runLabelFor(preset.label);
        options.dryRun = false; // the Run dialog's switch, which the project keeps, is not for this button
        const resp = await fetch(`${API_BASE}/api/queue`, {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ sessionId: DEFAULT_SESSION_ID, scenario, options }),
        });
        if (resp.ok) queued += 1;
      }
      void refreshQueue();
      // The queue concurrency is a GLOBAL setting; make its new value explicit so
      // a later single Run isn't surprised to inherit parallel execution.
      setStatus(`Queued ${queued}/${presets.length} scenarios. Queue now runs ${mode === 'sequential' ? 'one at a time (in order)' : `up to ${concurrency} at once`} — change it any time in the Queue tab. Results land in History → Analytics → Comparison.`);
      showToast(`Queued ${queued} scenario${queued === 1 ? '' : 's'}`, queued === presets.length ? 'success' : 'error');
    } catch (e) {
      showToast(e instanceof Error ? e.message : 'Batch run failed.', 'error');
    } finally {
      setBatchBusy(false);
    }
  }, [
    activeScenario, constraints, scenarioCatalog.scenarios, showToast, customDsl, prepareModelForBackend, model, setModel, handleSetQueueConcurrency,
    settings.solverThreads, settings.dateFormat, settings.solverType, settings.solveAcceptance, settings.objectiveAutoScale, settings.advancedSolve,
    settings.backend, settings.currencySymbol, queueCpuCount, filename, refreshQueue, setStatus,
  ]);

  const handleRunModel = async (staged = false) => {
    const snapshotCount = snapshotEnd - snapshotStart;
    // An empty / inverted window would solve nothing (or, server-side, fall back to
    // a single snapshot) and still look like a run: refuse it up front.
    if (!Number.isFinite(snapshotCount) || snapshotCount <= 0) {
      const msg = `Run blocked - the snapshot window ${snapshotStart} to ${snapshotEnd} is empty. `
        + 'Set the end after the start in the Run dialog.';
      setStatus(msg);
      showToast(msg, 'error');
      return;
    }
    // A load's full-model push may still be in flight (or may have failed): a run
    // submits by session id, so it must wait for - and check - the latest upload.
    if (!(await modelPushRef.current)) {
      const msg = 'Run blocked - the model has not reached the backend session. Reload the model and retry.';
      setStatus(msg);
      showToast(msg, 'error');
      return;
    }
    // Parse the constraint DSL with per-line errors: invalid lines are NOT
    // applied, and that must never be silent — warn loudly before the run so
    // "constraint I typed had a typo" can't masquerade as a clean result.
    const dslLines = parseConstraintDsl(customDsl);
    const dslErrors = dslLines.filter((line) => line.error);
    if (dslErrors.length > 0) {
      const first = dslErrors[0];
      showToast(
        `${dslErrors.length} custom-constraint line(s) have syntax errors and are NOT applied `
        + `(line ${first.lineNo}: ${first.error}). Fix them in Market & Policy → Advanced Constraints.`,
        'error',
      );
    }
    // A carrier constraint only binds when its carrier matches a GENERATOR's
    // carrier — the solver resolves `generators.carrier` and silently skips the
    // rest with a note nobody reads. Block the run instead: an ignored cap that
    // returns a clean-looking result is worse than no result (same reasoning as
    // the DSL syntax guard above).
    const unresolved = unresolvedCarrierConstraints(constraints, generatorCarriers(model));
    if (unresolved.length > 0) {
      const names = unresolved.map((c) => `“${c.label || c.metric}”`).join(', ');
      const known = generatorCarriers(model);
      showToast(
        `Run blocked — ${unresolved.length} enabled constraint(s) reference a carrier no generator uses: ${names}. `
        + (known.length > 0
          ? `This model's generator carriers are: ${known.join(', ')}. `
          : 'This model has no generator carriers. ')
        + 'Fix or disable them in Market & Policy → Standard Constraints.',
        'error',
      );
      return;
    }
    // Build the run body from a preset snapshot of the LIVE controls, via the
    // same pure builder the batch runner uses (so single + batch runs are
    // identical). captureCurrentScenario() is the inverse of applyScenarioPreset.
    const constraintSpecs = dslLines.map((line) => line.spec).filter((s): s is ConstraintSpec => !!s);
    const { scenario, options } = buildRunPayload(
      captureCurrentScenario(),
      {
        scenarioLabel: activeScenario?.label ?? null,
        filename,
        dateFormat: settings.dateFormat,
        solverThreads: settings.solverThreads,
        solverType: settings.solverType,
        solveAcceptance: settings.solveAcceptance,
        objectiveAutoScale: settings.objectiveAutoScale,
        advancedSolve: settings.advancedSolve,
        backend: settings.backend,
        currencySymbol: settings.currencySymbol,
      },
      constraintSpecs,
    );

    setRunDialogOpen(false);

    // Same ISO normalization as import/open so the backend always receives
    // canonical snapshot timestamps (and the grid stays in sync).
    const modelForRun = prepareModelForBackend(model);
    setModel(modelForRun);

    // Sync static edits to the session (MERGE — the browser only holds static
    // sheets; the backend keeps the heavy series it already has), then submit by
    // sessionId only. The backend snapshots the session model into the queue
    // item, so later edits can't change an already-queued run.
    try {
      await putStaticModel(modelForRun);
    } catch {
      setStatus('Could not sync the model to the backend session.');
      showToast('Could not reach the backend to start the run.', 'error');
      return;
    }

    if (dryRun) {
      setStatus('Validating model structure...');
      try {
        const response = await fetch(`${API_BASE}/api/validate`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ sessionId: DEFAULT_SESSION_ID, scenario, options }),
        });
        if (!response.ok) {
          const detail = await response.text().catch(() => '');
          throw new Error(detail || `Validation failed (HTTP ${response.status})`);
        }
        const result = await response.json();
        setValidateResult(result);
        // Don't auto-switch tabs — the pass/fail is reported via the toast/status
        // below; the user opens Analytics → Validation themselves for detail.
        const vMsg = result.valid ? 'Validation passed.' : `Validation failed: ${result.errors.length} error(s).`;
        setStatus(vMsg);
        showToast(vMsg, result.valid ? 'success' : 'error');
      } catch (error) {
        const msg = error instanceof Error ? error.message : 'Validation request failed.';
        setStatus(msg);
        showToast(msg, 'error');
      }
      return;
    }

    // Enqueue the run on the backend's serial queue and return immediately. The
    // queue poller notifies on completion and the finished run appears in
    // History — the UI never blocks on a live solve here. ``staged`` parks the
    // job ("Queue next Run") so it won't auto-run until the user activates it
    // from the Queue tab; the default ("Run") runs now if idle, else next.
    setStatus(staged ? `Staging run — ${snapshotCount} snapshots…` : `Queuing run — ${snapshotCount} snapshots…`);
    try {
      const resp = await fetch(`${API_BASE}/api/queue${staged ? '?staged=true' : ''}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        // Stated, because the project may still hold the switch as it was a moment ago.
        body: JSON.stringify({ sessionId: DEFAULT_SESSION_ID, scenario, options: { ...options, dryRun: false } }),
      });
      if (!resp.ok) {
        throw new Error((await resp.text()) || `Failed to queue run (status ${resp.status}).`);
      }
      const { position } = (await resp.json()) as { id: string; position: number };
      if (staged) {
        setStatus('Run staged. Activate it from the Queue tab when you want it to run.');
        showToast('Run staged for later', 'info');
      } else {
        const posMsg = position > 1 ? ` — position ${position} in queue` : '';
        setStatus(`Run queued${posMsg}. You'll be notified when it finishes; it then appears in History.`);
        showToast(`Run queued${posMsg}`, 'info');
      }
      void refreshQueue();
    } catch (error) {
      const msg = error instanceof Error ? error.message : 'Failed to queue run.';
      setStatus(msg);
      showToast(msg, 'error');
    }
  };

  // "Export LP" in the Run dialog: the same run body as a run, written to an LP file on the server and downloaded; nothing is solved.
  const [exportLpBusy, setExportLpBusy] = useState(false);
  const handleExportLp = async () => {
    setExportLpBusy(true);
    try {
      if (!(await modelPushRef.current)) throw new Error('The model has not reached the backend session. Reload the model and retry.');
      const constraintSpecs = parseConstraintDsl(customDsl).map((line) => line.spec).filter((s): s is ConstraintSpec => !!s);
      const { scenario, options } = buildRunPayload(
        captureCurrentScenario(),
        {
          scenarioLabel: activeScenario?.label ?? null, filename, dateFormat: settings.dateFormat,
          solverThreads: settings.solverThreads, solverType: settings.solverType, solveAcceptance: settings.solveAcceptance,
          objectiveAutoScale: settings.objectiveAutoScale, advancedSolve: settings.advancedSolve, currencySymbol: settings.currencySymbol, backend: settings.backend,
        },
        constraintSpecs,
      );
      await putStaticModel(prepareModelForBackend(model));
      const info = await exportAndDownloadLp({ scenario, options }, `${(activeScenario?.label ?? 'model').replace(/[^A-Za-z0-9_.-]+/g, '_')}.lp`);
      showToast(`LP exported: ${info.variables} variables, ${info.constraints} constraints, ${Math.round(info.bytes / 1024)} KB`, 'success');
    } catch (e) {
      showToast(e instanceof Error ? e.message : 'LP export failed', 'error');
    } finally {
      setExportLpBusy(false);
    }
  };

  return {
    buildExportBody, batchBusy, handleRunBatch, handleRunModel, exportLpBusy, handleExportLp,
  };
}

export type RunSubmit = ReturnType<typeof useRunSubmit>;
