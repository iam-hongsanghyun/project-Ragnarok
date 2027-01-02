import { PLACE_SESSION } from 'app/place/session';
import { useCallback, useEffect, useRef, useState } from 'react';
import { getSessionFullModel } from 'app/session/api/session';
import type { ModelLoad } from 'app/session/useModelLoad';
import type { WorkingModel } from 'app/session/useWorkingModel';
import type { AppSettings } from 'app/project_settings/logic/types';
import type { RunControls } from 'app/run_settings/useRunControls';
import type { StoredRuns } from 'app/runs/useStoredRuns';
import { API_BASE, SETTINGS_DEFAULTS } from 'app/constants';
import { CustomConstraint, QueueJob, WorkspaceTab } from 'app/types';
import { useToast } from 'app/components/Toast';
import { useServerChange } from 'app/hooks/useServerChange';
import { refusalText } from 'app/utils/postJson';

/** The queue on the backend: polling, notices when a run ends, and the actions on its rows. */
export function useRunQueue({
  workingModel, runControls, modelLoad, storedRuns, settings, updateSettings, setTab, setStatus,
}: {
  workingModel: WorkingModel;
  runControls: RunControls;
  modelLoad: ModelLoad;
  storedRuns: StoredRuns;
  settings: AppSettings;
  updateSettings: (patch: Partial<AppSettings>) => void;
  setTab: (tab: WorkspaceTab) => void;
  setStatus: React.Dispatch<React.SetStateAction<string>>;
}) {
  const { showToast } = useToast();
  const { refreshSeriesCounts } = workingModel;
  const { setSnapshotStart, setSnapshotEnd, setSnapshotWeight, setConstraints, setCarbonPrice } = runControls;
  const { resetForNewModel } = modelLoad;
  const { refreshBackendRuns } = storedRuns;

  // Server-side run queue. Runs are enqueued and execute up to `queueConcurrency`
  // at a time (1 = serial queue, the default); the frontend polls /api/queue,
  // shows retained queue rows in Run → Queue, and is notified when active rows
  // finish (successful runs also appear in History).
  const [queueJobs, setQueueJobs] = useState<QueueJob[]>([]);
  const [queueConcurrency, setQueueConcurrency] = useState(1);
  const [queueCpuCount, setQueueCpuCount] = useState(1);
  const seenTerminalRef = useRef<Set<string>>(new Set());
  const queueStatusRef = useRef<Map<string, QueueJob['status']>>(new Map());

  // ── Run queue polling ──────────────────────────────────────────────────────
  // Always poll the queue (regardless of tab) so a completion notification fires
  // wherever the user is. On each tick: refresh the visible (queued/running)
  // jobs, and for any job that newly reached a terminal state, toast once and
  // refresh History (where the finished run now lives).
  const refreshQueue = useCallback(async (): Promise<void> => {
    try {
      const resp = await fetch(`${API_BASE}/api/queue`);
      if (!resp.ok) return;
      const data = await resp.json();
      const jobs: QueueJob[] = Array.isArray(data.jobs) ? data.jobs : [];
      if (typeof data.concurrency === 'number') setQueueConcurrency(data.concurrency);
      if (typeof data.cpuCount === 'number') setQueueCpuCount(data.cpuCount);
      const previousStatuses = queueStatusRef.current;
      setQueueJobs(jobs);
      let anyFinished = false;
      for (const job of jobs) {
        const previous = previousStatuses.get(job.id);
        const becameTerminal =
          (previous === 'queued' || previous === 'running')
          && (job.status === 'done' || job.status === 'error' || job.status === 'cancelled');
        // Keyed by id AND start/finish time: a re-run reuses the job id, so an id-only
        // set swallowed every notification after the first run of that item.
        const runKey = `${job.id}|${job.startedAt ?? ''}|${job.finishedAt ?? ''}`;
        if (becameTerminal && !seenTerminalRef.current.has(runKey)) {
          seenTerminalRef.current.add(runKey);
          anyFinished = true;
          if (job.status === 'done') {
            showToast(`Run "${job.label}" finished — added to History`, 'success');
          } else if (job.status === 'error') {
            showToast(`Run "${job.label}" failed: ${job.error ?? 'unknown error'}`, 'error');
          } else {
            showToast(`Run "${job.label}" cancelled`, 'info');
          }
          window.dispatchEvent(new CustomEvent('ragnarok:log-refresh'));
        }
      }
      queueStatusRef.current = new Map(jobs.map((job) => [job.id, job.status]));
      if (anyFinished) {
        void refreshBackendRuns();
        // The note that a run waits (useRunSubmit) is over once nothing runs any more.
        if (!jobs.some((job) => job.status === 'queued' || job.status === 'running')) setStatus((now) => (now.startsWith('Run queued') ? '' : now));
      }
    } catch {
      /* backend unreachable — leave the queue as-is */
    }
  }, [showToast, refreshBackendRuns, setStatus]);

  // Set how many solves run at once (1 = serial queue). The backend clamps to
  // the core count and persists the choice; running jobs are never interrupted.
  /** Set the queue's concurrency; resolves to the value the SERVER applied.
   *
   *  The backend clamps to the CPU count, so the requested number and the
   *  effective one can differ — a caller reporting the mode to the user must quote
   *  what came back. Resolves to null when the update failed, so a caller can avoid
   *  claiming a mode change that never happened. */
  const handleSetQueueConcurrency = useCallback(async (value: number): Promise<number | null> => {
    try {
      const resp = await fetch(`${API_BASE}/api/queue/concurrency`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ value }),
      });
      if (!resp.ok) throw new Error((await resp.text()) || 'Failed to update concurrency.');
      const data = await resp.json();
      const applied = typeof data.concurrency === 'number' ? data.concurrency : null;
      if (applied !== null) setQueueConcurrency(applied);
      if (typeof data.cpuCount === 'number') setQueueCpuCount(data.cpuCount);
      showToast(
        applied !== null && applied > 1
          ? `Running up to ${applied} solves at once`
          : 'Queue mode — one solve at a time',
        'info',
      );
      void refreshQueue();
      return applied;
    } catch (error) {
      showToast(error instanceof Error ? error.message : 'Failed to update concurrency.', 'error');
      return null;
    }
  }, [showToast, refreshQueue]);

  // Poll fast (2.5s) while jobs are active so the Queue page stays live and the
  // completion toast fires promptly; back off to a slow heartbeat (15s) when the
  // queue is empty (a new run is enqueued from this same client, which refreshes
  // immediately, so idle fast-polling would just be wasted chatter).
  const activeQueueJobs = queueJobs.filter((job) => job.status === 'queued' || job.status === 'running');
  const hasActiveJobs = activeQueueJobs.length > 0;
  const activePollMs = Math.max(500, (settings.queuePollSeconds ?? SETTINGS_DEFAULTS.queuePollSeconds) * 1000);
  useEffect(() => {
    void refreshQueue();
    // Active: user-configured interval (Run → Queue → Solver). Idle: a slow
    // heartbeat (>= 15s) since a new run is enqueued from this client anyway.
    const timer = setInterval(() => void refreshQueue(), hasActiveJobs ? activePollMs : Math.max(15000, activePollMs));
    return () => clearInterval(timer);
  }, [refreshQueue, hasActiveJobs, activePollMs]);
  // A run or queue item added, renamed or removed elsewhere (an agent's submit_solve) shows at once.
  useServerChange(['queue', 'runs', 'optimise', 'solve'], () => {
    void refreshQueue();
    void refreshBackendRuns();
  });

  const handleCancelQueueItem = useCallback(async (id: string) => {
    try {
      await fetch(`${API_BASE}/api/queue/${encodeURIComponent(id)}/cancel`, { method: 'POST' });
    } catch {
      /* ignore — the next poll reflects the real server state */
    }
    void refreshQueue();
  }, [refreshQueue]);

  const handleRerunQueueItem = useCallback(async (id: string) => {
    try {
      const resp = await fetch(`${API_BASE}/api/queue/${encodeURIComponent(id)}/rerun`, { method: 'POST' });
      if (!resp.ok) throw new Error(await refusalText(resp, `Failed to rerun queued model (status ${resp.status}).`));
      const { position } = (await resp.json()) as { position?: number };
      const posMsg = position && position > 1 ? ` — position ${position} in queue` : '';
      showToast(`Run queued${posMsg}`, 'info');
    } catch (error) {
      showToast(error instanceof Error ? error.message : 'Failed to rerun queued model.', 'error');
    }
    void refreshQueue();
  }, [refreshQueue, showToast]);

  const handleDeleteQueueItem = useCallback(async (id: string) => {
    try {
      await fetch(`${API_BASE}/api/queue/${encodeURIComponent(id)}`, { method: 'DELETE' });
    } catch {
      /* ignore — the next poll reflects the real server state */
    }
    void refreshQueue();
  }, [refreshQueue]);

  // Import project (Run → Queue): load a queued/finished item's retained model
  // snapshot into the editor as a new working project. The backend writes it to
  // the session; we then rehydrate the editor from there (static sheets only —
  // series stay server-side and page into the grid). A subsequent Run/Queue
  // makes a NEW entry, so the original queue card is left untouched.
  const handleImportQueueItem = useCallback(async (id: string) => {
    try {
      // Name the target session explicitly rather than leaning on the server's
      // default — the editor's session is the one that must receive the model.
      const resp = await fetch(
        `${API_BASE}/api/queue/${encodeURIComponent(id)}/import`
        + `?session_id=${encodeURIComponent(PLACE_SESSION)}`,
        { method: 'POST' },
      );
      if (!resp.ok) throw new Error((await resp.text()) || 'Import failed.');
      const meta = (await resp.json()) as {
        filename?: string;
        snapshotStart?: number | null;
        snapshotEnd?: number | null;
        snapshotWeight?: number | null;
        scenario?: {
          carbonPrice?: number | null;
          discountRate?: number | null;
          constraints?: CustomConstraint[];
        };
      };
      const savedModel = await getSessionFullModel({ staticOnly: true });
      if (!savedModel) throw new Error('Imported model could not be read back from the session.');
      resetForNewModel(savedModel, meta.filename, { pushToSession: false });
      // The rehydrated model is static-only, so resetForNewModel counted zero
      // series rows — relearn them from the session meta or the Model tree lists
      // no temporal sheets at all (every sibling import path does this).
      await refreshSeriesCounts();
      // Restore the queued run's controls. The queue payload is the only place
      // they survive, and resetForNewModel has just reset the window to the
      // model's full range — so apply them after it, not before.
      if (typeof meta.snapshotStart === 'number') setSnapshotStart(meta.snapshotStart);
      if (typeof meta.snapshotEnd === 'number') setSnapshotEnd(meta.snapshotEnd);
      if (typeof meta.snapshotWeight === 'number') setSnapshotWeight(meta.snapshotWeight);
      const queuedScenario = meta.scenario ?? {};
      if (queuedScenario.carbonPrice !== undefined) setCarbonPrice(queuedScenario.carbonPrice);
      if (queuedScenario.discountRate !== undefined) {
        updateSettings({ discountRate: queuedScenario.discountRate });
      }
      if (Array.isArray(queuedScenario.constraints)) setConstraints(queuedScenario.constraints);
      setTab('Model');
      showToast('Imported queued model into the editor', 'success');
    } catch (error) {
      showToast(error instanceof Error ? error.message : 'Failed to import queued model.', 'error');
    }
  }, [
    resetForNewModel, refreshSeriesCounts, setSnapshotStart, setSnapshotEnd, setSnapshotWeight, setCarbonPrice, setConstraints, setTab, showToast,
    updateSettings,
  ]);

  return {
    queueJobs, activeQueueJobs, queueConcurrency, queueCpuCount, refreshQueue, handleSetQueueConcurrency, handleCancelQueueItem,
    handleRerunQueueItem, handleDeleteQueueItem, handleImportQueueItem,
  };
}

export type RunQueue = ReturnType<typeof useRunQueue>;
