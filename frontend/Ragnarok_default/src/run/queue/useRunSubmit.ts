import { useCallback, useState } from 'react';
import { DEFAULT_SESSION_ID, putStaticModel } from 'app/session/api/session';
import { flushAppState } from 'app/project_settings/logic/appState';
import type { WorkingModel } from 'app/session/useWorkingModel';
import type { AppSettings } from 'app/project_settings/logic/types';
import { generatorCarriers, sameConstraintSet, unresolvedCarrierConstraints } from 'app/run_settings/logic/constraints';
import { dslRunProblem, dslToSpecs } from 'app/run_settings/logic/modelSettings';
import type { ShownRun } from 'app/runs/useShownRun';
import { exportAndDownloadLp } from 'run/queue/options/api/optimise';
import { buildRunPayload } from 'app/run_settings/logic/buildRunPayload';
import type { RunControls } from 'app/run_settings/useRunControls';
import type { Scenarios } from 'app/run_settings/useScenarios';
import { API_BASE } from 'app/constants';
import { ScenarioPreset } from 'app/types';
import { useToast } from 'app/components/Toast';
import { refusalText } from 'app/utils/postJson';
import { APP_STATE_LIVE_EVENT } from 'app/project_settings/logic/appState';
import type { RunStart } from 'app/run_settings/logic/runChoice';
import type { RunQueue } from './useRunQueue';
import { use } from 'app/register/register';

const runFlowRemote = use('flow.runFlowRemote');
const startStoredRun = use('stages.startStoredRun');

/** Starts work from the live settings: a run, a batch of scenarios, a validation, an LP file. */
export function useRunSubmit({
  workingModel, runControls, scenarios, shownRun, runQueue, settings, setStatus, closeRunBox, onCompaniesStarted, onFlowStarted,
}: {
  workingModel: WorkingModel;
  runControls: RunControls;
  scenarios: Scenarios;
  shownRun: ShownRun;
  runQueue: RunQueue;
  settings: AppSettings;
  setStatus: (status: string) => void;
  closeRunBox: () => void;
  /** A simulation of companies was started: it runs beside the queue. */
  onCompaniesStarted: () => void;
  /** The Flow was started: its page shows how far it is. */
  onFlowStarted: () => void;
}) {
  const { showToast } = useToast();
  const { model, setModel, modelPushRef, prepareModelForBackend } = workingModel;
  const { snapshotStart, snapshotEnd, constraints, customDsl, captureCurrentScenario, captureChoice, applyChoice } = runControls;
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
    // the live table — so edits made in Market → Policy → Constraints that were not saved back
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
        + 'Run → Scenarios → Scenarios to save them, or use the top-bar Run button to run the live settings.',
        'error',
      );
      return;
    }
    const dslProblem = dslRunProblem(customDsl);
    if (dslProblem) {
      showToast(dslProblem, 'error');
      return;
    }
    setBatchBusy(true);
    try {
      // Custom-DSL constraints are shared across all scenarios (per-model).
      const constraintSpecs = dslToSpecs(customDsl);
      const modelForRun = prepareModelForBackend(model);
      setModel(modelForRun);
      await Promise.all([putStaticModel(modelForRun), flushAppState()]);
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
        enableLoadShedding: settings.enableLoadShedding,
        loadSheddingCost: settings.loadSheddingCost,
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
      const refused = new Set<string>();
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
        else refused.add(await refusalText(resp, `Failed to queue run (status ${resp.status}).`));
      }
      void refreshQueue();
      // The queue concurrency is a GLOBAL setting; make its new value explicit so
      // a later single Run isn't surprised to inherit parallel execution.
      setStatus(`Queued ${queued}/${presets.length} scenarios. Queue now runs ${mode === 'sequential' ? 'one at a time (in order)' : `up to ${concurrency} at once`} — change it any time in Run → Queue. Results land in History → Analytics → Comparison.`);
      showToast([`Queued ${queued} scenario${queued === 1 ? '' : 's'}.`, ...refused].join(' '), queued === presets.length ? 'success' : 'error');
    } catch (e) {
      showToast(e instanceof Error ? e.message : 'Batch run failed.', 'error');
    } finally {
      setBatchBusy(false);
    }
  }, [
    activeScenario, constraints, scenarioCatalog.scenarios, showToast, customDsl, prepareModelForBackend, model, setModel, handleSetQueueConcurrency,
    settings.solverThreads, settings.dateFormat, settings.solverType, settings.solveAcceptance, settings.objectiveAutoScale, settings.advancedSolve,
    settings.backend, settings.enableLoadShedding, settings.loadSheddingCost, queueCpuCount, filename, refreshQueue, setStatus,
  ]);

  /** The body of a run of the run box: the live settings with its choice over them. */
  const bodyOf = (start: RunStart) => {
    const { preset, advancedSolve } = captureChoice(start);
    const body = buildRunPayload(
      preset,
      {
        scenarioLabel: activeScenario?.label ?? null,
        filename,
        dateFormat: settings.dateFormat,
        solverThreads: settings.solverThreads,
        solverType: settings.solverType,
        solveAcceptance: settings.solveAcceptance,
        objectiveAutoScale: settings.objectiveAutoScale,
        advancedSolve,
        backend: settings.backend,
      },
      dslToSpecs(customDsl),
    );
    return start.way === 'chain' ? { ...body, options: { ...body.options, chainRun: true } } : body; // the stages of the project
  };

  /** The simulation of companies has its own way and its own settings; nothing of the run settings is stored for it. */
  const startCompanies = async () => {
    try {
      if (!(await modelPushRef.current)) throw new Error('The model has not reached the backend session. Reload the model and retry.');
      await Promise.all([putStaticModel(prepareModelForBackend(model)), flushAppState()]);
      const run = await startStoredRun();
      closeRunBox();
      setStatus(`Simulation of companies started: ${run.title || run.run}.`);
      showToast('Simulation of companies started', 'info');
      onCompaniesStarted();
    } catch (error) {
      const msg = error instanceof Error ? error.message : 'The simulation could not be started.';
      setStatus(msg);
      showToast(msg, 'error');
    }
  };

  /** The Flow of the project, by its own way. Its boxes hold the settings of each solve; nothing of the run settings is stored for it. */
  const startFlow = async () => {
    try {
      if (!(await modelPushRef.current)) throw new Error('The model has not reached the backend session. Reload the model and retry.');
      await Promise.all([putStaticModel(prepareModelForBackend(model)), flushAppState()]);
      const out = await runFlowRemote();
      closeRunBox();
      const msg = `Flow: ${out.submittedJobs.length} solve(s) queued.${out.waiting.length > 0 ? ` ${out.waiting.length} box(es) wait for a result: run the Flow again when it is there.` : ''}`;
      setStatus(msg);
      showToast(msg, 'info');
      window.dispatchEvent(new CustomEvent(APP_STATE_LIVE_EVENT, { detail: ['ragnarok:flow:definition'] })); // its page may be open already
      onFlowStarted();
      void refreshQueue();
    } catch (error) {
      const msg = error instanceof Error ? error.message : 'The Flow could not be started.';
      setStatus(msg);
      showToast(msg, 'error');
    }
  };

  const handleRunModel = async (start: RunStart, staged = false) => {
    if (start.way === 'companies') { await startCompanies(); return; }
    if (start.way === 'flow') { await startFlow(); return; }
    const snapshotCount = snapshotEnd - snapshotStart;
    // An empty / inverted window would solve nothing (or, server-side, fall back to
    // a single snapshot) and still look like a run: refuse it up front.
    if (!Number.isFinite(snapshotCount) || snapshotCount <= 0) {
      const msg = `Run blocked - the snapshot window ${snapshotStart} to ${snapshotEnd} is empty. `
        + 'Set the end after the start in Structure → Horizon → Simulation window.';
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
    // A constraint line with a typo stops the run: solved without it, the result
    // would look clean and leave out what the user asked for.
    const dslProblem = dslRunProblem(customDsl);
    if (dslProblem) {
      setStatus(dslProblem);
      showToast(dslProblem, 'error');
      return;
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
        + 'Fix or disable them in Market → Policy → Constraints → Standard Constraints.',
        'error',
      );
      return;
    }
    // The same pure builder the batch runner uses, so single and batch runs are identical.
    const { scenario, options } = bodyOf(start);
    applyChoice(start);
    closeRunBox();

    // Same ISO normalization as import/open so the backend always receives
    // canonical snapshot timestamps (and the grid stays in sync).
    const modelForRun = prepareModelForBackend(model);
    setModel(modelForRun);

    // Sync static edits to the session (MERGE — the browser only holds static
    // sheets; the backend keeps the heavy series it already has), then submit by
    // sessionId only. The backend snapshots the session model into the queue
    // item, so later edits can't change an already-queued run.
    try {
      await Promise.all([putStaticModel(modelForRun), flushAppState()]);
    } catch {
      setStatus('Could not sync the model to the backend session.');
      showToast('Could not reach the backend to start the run.', 'error');
      return;
    }

    if (start.dryRun) {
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
    // from Run → Queue; the default ("Run") runs now if idle, else next.
    setStatus(staged ? `Staging run — ${snapshotCount} snapshots…` : `Queuing run — ${snapshotCount} snapshots…`);
    try {
      const resp = await fetch(`${API_BASE}/api/queue${staged ? '?staged=true' : ''}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        // Stated, because the project may still hold the switch as it was a moment ago.
        body: JSON.stringify({ sessionId: DEFAULT_SESSION_ID, scenario, options: { ...options, dryRun: false } }),
      });
      if (!resp.ok) {
        throw new Error(await refusalText(resp, `Failed to queue run (status ${resp.status}).`));
      }
      const { position } = (await resp.json()) as { id: string; position: number };
      if (staged) {
        setStatus('Run staged. Activate it from Run → Queue when you want it to run.');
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

  // "Export LP" in the Run dialog: the same run body as a run, written to an LP file on the server and downloaded; nothing is solved or stored.
  const [exportLpBusy, setExportLpBusy] = useState(false);
  const handleExportLp = async (start: RunStart) => {
    setExportLpBusy(true);
    try {
      if (!(await modelPushRef.current)) throw new Error('The model has not reached the backend session. Reload the model and retry.');
      const dslProblem = dslRunProblem(customDsl);
      if (dslProblem) throw new Error(dslProblem);
      const { scenario, options } = bodyOf(start);
      await Promise.all([putStaticModel(prepareModelForBackend(model)), flushAppState()]);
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
