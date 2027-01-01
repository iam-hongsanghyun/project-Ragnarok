/**
 * Queue view — the backend's run queue.
 *
 * Runs execute up to "Parallel runs" at a time (1 = serial queue, the default).
 * A core-budget bar shows how many CPU cores the running solves are using out of
 * what's available. Rows stay single-line; single and multi-row actions (Run,
 * Rerun, Cancel, Import project, Delete) live in a right-click context menu
 * (also reachable via each row's subtle `⋮` button).
 */
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { QueueJob } from 'app/types';
import { formatRelTime } from 'app/utils/formatRelTime';
import { estimateText } from 'app/utils/runProgress';
import { RunProgressStatus } from 'run/queue/RunProgressStatus';
import { RunTiming } from 'app/components/RunTiming';
import { formatInstant } from 'app/utils/helpers';
import { solvedText } from 'app/utils/solved';

export interface QueueViewProps {
  jobs: QueueJob[];
  /** Max solves running at once (1 = serial queue). */
  concurrency: number;
  /** Cores available on the host — the ceiling for concurrency and the bar. */
  cpuCount: number;
  onSetConcurrency: (value: number) => void;
  onCancel: (id: string) => void;
  onRerun: (id: string) => void;
  onImport: (id: string) => void;
  onDelete: (id: string) => void;
}

export interface QueueMenuSummary {
  cancellable: QueueJob[];
  runnableStaged: QueueJob[];
  rerunnable: QueueJob[];
  importable: QueueJob | null;
  deletable: QueueJob[];
}

function isJobActive(job: QueueJob): boolean {
  return job.status === 'running' || job.status === 'queued' || job.status === 'staged';
}

/** Compute which batch/single actions apply to a set of selected queue jobs. */
export function summarizeQueueSelection(targets: readonly QueueJob[]): QueueMenuSummary {
  const cancellable = targets.filter((j) => isJobActive(j));
  const runnableStaged = targets.filter((j) => j.status === 'staged');
  const rerunnable = targets.filter((j) => !isJobActive(j) && j.payloadAvailable !== false);
  const importable = targets.length === 1 && targets[0].payloadAvailable !== false ? targets[0] : null;
  return {
    cancellable,
    runnableStaged,
    rerunnable,
    importable,
    deletable: [...targets],
  };
}

interface ContextMenuState {
  x: number;
  y: number;
  targetIds: string[];
}

export function QueueView({
  jobs, concurrency, cpuCount, onSetConcurrency, onCancel, onRerun, onImport, onDelete,
}: QueueViewProps) {
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [lastClickedId, setLastClickedId] = useState<string | null>(null);
  const [menu, setMenu] = useState<ContextMenuState | null>(null);
  const menuRef = useRef<HTMLDivElement | null>(null);

  const jobById = useMemo(() => new Map(jobs.map((j) => [j.id, j])), [jobs]);

  // Keep only IDs that still exist in the live queue.
  const activeSelected = useMemo(
    () => selectedIds.filter((id) => jobById.has(id)),
    [selectedIds, jobById],
  );
  const selectedSet = useMemo(() => new Set(activeSelected), [activeSelected]);
  const allSelected = jobs.length > 0 && activeSelected.length === jobs.length;

  const closeMenu = useCallback(() => setMenu(null), []);

  useEffect(() => {
    if (!menu) return undefined;
    const onPointerDown = (e: MouseEvent) => {
      if (menuRef.current && menuRef.current.contains(e.target as Node)) return;
      closeMenu();
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') closeMenu();
    };
    window.addEventListener('mousedown', onPointerDown);
    window.addEventListener('keydown', onKeyDown);
    window.addEventListener('scroll', closeMenu, true);
    return () => {
      window.removeEventListener('mousedown', onPointerDown);
      window.removeEventListener('keydown', onKeyDown);
      window.removeEventListener('scroll', closeMenu, true);
    };
  }, [menu, closeMenu]);

  const toggleSelectId = useCallback((id: string, shiftKey: boolean) => {
    if (shiftKey && lastClickedId && lastClickedId !== id) {
      const a = jobs.findIndex((j) => j.id === lastClickedId);
      const b = jobs.findIndex((j) => j.id === id);
      if (a >= 0 && b >= 0) {
        const [lo, hi] = a < b ? [a, b] : [b, a];
        const rangeIds = jobs.slice(lo, hi + 1).map((j) => j.id);
        setSelectedIds((prev) => Array.from(new Set([...prev.filter((x) => jobById.has(x)), ...rangeIds])));
        setLastClickedId(id);
        return;
      }
    }
    setSelectedIds((prev) => {
      const cleaned = prev.filter((x) => jobById.has(x));
      return cleaned.includes(id) ? cleaned.filter((x) => x !== id) : [...cleaned, id];
    });
    setLastClickedId(id);
  }, [jobs, jobById, lastClickedId]);

  const handleRowClick = useCallback((id: string, e: React.MouseEvent) => {
    if (e.shiftKey) {
      toggleSelectId(id, true);
    } else if (e.ctrlKey || e.metaKey) {
      toggleSelectId(id, false);
    } else {
      setSelectedIds((prev) => (prev.length === 1 && prev[0] === id ? [] : [id]));
      setLastClickedId(id);
    }
  }, [toggleSelectId]);

  const openMenuForJob = useCallback((jobId: string, clientX: number, clientY: number) => {
    const targetIds = selectedSet.has(jobId) ? activeSelected : [jobId];
    if (!selectedSet.has(jobId)) {
      setSelectedIds([jobId]);
      setLastClickedId(jobId);
    }
    const maxW = typeof window !== 'undefined' ? window.innerWidth : 1200;
    const maxH = typeof window !== 'undefined' ? window.innerHeight : 800;
    const x = Math.max(8, Math.min(clientX, maxW - 220));
    const y = Math.max(8, Math.min(clientY, maxH - 220));
    setMenu({ x, y, targetIds });
  }, [activeSelected, selectedSet]);

  const menuTargets = useMemo(
    () => (menu ? menu.targetIds.map((id) => jobById.get(id)).filter((j): j is QueueJob => Boolean(j)) : []),
    [menu, jobById],
  );
  const menuSummary = useMemo(() => summarizeQueueSelection(menuTargets), [menuTargets]);

  // Only "queued" items get a live position number; "staged" jobs are parked
  // and never auto-run, so they're numbered separately as "(paused)".
  let queuePos = 0;

  // Cores in use right now = sum over the running solves. Over-subscribed only
  // happens when the user pins explicit thread counts that exceed the host.
  const running = jobs.filter((j) => j.status === 'running');
  const assigned = running.reduce((sum, j) => sum + (j.cores ?? 0), 0);
  const max = Math.max(1, cpuCount);
  const over = assigned > max;
  const fillPct = Math.min(100, (assigned / max) * 100);

  return (
    <div className="history-view">
      <div className="queue-toolbar">
        <label className="queue-conc-control">
          <span className="queue-conc-label">Parallel runs</span>
          <select
            className="queue-conc-select"
            value={Math.min(concurrency, max)}
            onChange={(e) => onSetConcurrency(Number(e.target.value))}
          >
            {Array.from({ length: max }, (_, i) => i + 1).map((n) => (
              <option key={n} value={n}>
                {n === 1 ? '1 — Queue (one at a time)' : `${n} — Concurrent`}
              </option>
            ))}
          </select>
        </label>

        <div className="queue-core-budget" title={`${assigned} of ${max} cores assigned to running solves`}>
          <div className="queue-core-bar">
            <span
              className={`queue-core-fill${over ? ' is-over' : ''}`}
              style={{ width: `${fillPct}%` }}
            />
          </div>
          <span className={`queue-core-text${over ? ' is-over' : ''}`}>
            Cores in use: {assigned} / {max}{over ? ' — over-subscribed' : ''}
          </span>
        </div>
      </div>

      <p className="sg-setting-hint queue-conc-hint">
        {concurrency > 1
          ? `Up to ${concurrency} solves run at once.`
          : 'Solves run one at a time.'}{' '}
        An explicit thread count (Run → Queue → Solver) is honoured as-is; <b>Auto</b>{' '}
        splits cores evenly across the parallel-runs setting (≈{Math.max(1, Math.floor(max / Math.max(1, concurrency)))} each now).
        Leave headroom to avoid over-subscribing the CPU.
      </p>

      {jobs.length === 0 ? (
        <div className="history-empty">
          The queue is empty — click Run to queue a solve, or "Queue next Run" to
          stage one for later. {concurrency > 1
            ? `Up to ${concurrency} run at a time`
            : 'Runs execute one at a time'} and stay here until deleted.
        </div>
      ) : (
        <>
          <div className="queue-selection-bar">
            <label className="history-select-all">
              <input
                type="checkbox"
                data-queue-select-all
                checked={allSelected}
                onChange={(e) => setSelectedIds(e.target.checked ? jobs.map((j) => j.id) : [])}
              />
              <span>Select all ({jobs.length})</span>
            </label>
            {activeSelected.length > 0 ? (
              <span className="queue-selection-info">
                <strong>{activeSelected.length}</strong> selected — right-click a selected row for batch actions
                <button
                  type="button"
                  className="queue-clear-sel-btn"
                  onClick={() => setSelectedIds([])}
                >
                  Clear
                </button>
              </span>
            ) : (
              <span className="queue-selection-info">
                Right-click any row for actions · Shift/Ctrl+click or check rows for batch actions
              </span>
            )}
          </div>

          <div className="queue-list-scroll">
            <div className="history-list queue-list">
              {jobs.map((job) => {
                if (job.status === 'queued') queuePos += 1;
                return (
                  <QueueRow
                    key={job.id}
                    job={job}
                    position={job.status === 'queued' ? queuePos : null}
                    selected={selectedSet.has(job.id)}
                    onToggleCheckbox={(shiftKey) => toggleSelectId(job.id, shiftKey)}
                    onRowClick={(e) => handleRowClick(job.id, e)}
                    onContextMenu={(e) => {
                      e.preventDefault();
                      openMenuForJob(job.id, e.clientX, e.clientY);
                    }}
                    onOpenMenuButton={(e) => {
                      e.stopPropagation();
                      const r = (e.currentTarget as HTMLElement).getBoundingClientRect();
                      openMenuForJob(job.id, r.right - 180, r.bottom + 4);
                    }}
                  />
                );
              })}
            </div>
          </div>
        </>
      )}

      {menu && menuTargets.length > 0 && (
        <div
          ref={menuRef}
          className="queue-context-menu"
          role="menu"
          aria-label="Queue item actions"
          style={{ left: menu.x, top: menu.y }}
          onContextMenu={(e) => e.preventDefault()}
        >
          <div className="queue-context-header">
            {menuTargets.length === 1 ? menuTargets[0].label : `${menuTargets.length} items selected`}
          </div>

          {menuSummary.runnableStaged.length > 0 && (
            <button
              type="button"
              role="menuitem"
              className="queue-context-item"
              onClick={() => {
                menuSummary.runnableStaged.forEach((j) => onRerun(j.id));
                closeMenu();
              }}
            >
              {menuTargets.length > 1 ? `Run (${menuSummary.runnableStaged.length} paused)` : 'Run'}
            </button>
          )}

          {menuSummary.rerunnable.length > 0 && (
            <button
              type="button"
              role="menuitem"
              className="queue-context-item"
              onClick={() => {
                menuSummary.rerunnable.forEach((j) => onRerun(j.id));
                closeMenu();
              }}
            >
              {menuTargets.length > 1 ? `Rerun (${menuSummary.rerunnable.length})` : 'Rerun'}
            </button>
          )}

          {menuSummary.cancellable.length > 0 && (
            <button
              type="button"
              role="menuitem"
              className="queue-context-item"
              onClick={() => {
                menuSummary.cancellable.forEach((j) => onCancel(j.id));
                closeMenu();
              }}
            >
              {menuTargets.length > 1 ? `Cancel (${menuSummary.cancellable.length})` : 'Cancel'}
            </button>
          )}

          {menuSummary.importable && (
            <button
              type="button"
              role="menuitem"
              className="queue-context-item"
              title="Load this run's model into the editor as a new project"
              onClick={() => {
                onImport(menuSummary.importable!.id);
                closeMenu();
              }}
            >
              Import project
            </button>
          )}

          <div className="queue-context-sep" />

          <button
            type="button"
            role="menuitem"
            className="queue-context-item is-danger"
            onClick={() => {
              const ids = menuSummary.deletable.map((j) => j.id);
              ids.forEach((id) => onDelete(id));
              setSelectedIds((prev) => prev.filter((id) => !ids.includes(id)));
              closeMenu();
            }}
          >
            {menuTargets.length > 1 ? `Delete (${menuSummary.deletable.length})` : 'Delete'}
          </button>
        </div>
      )}
    </div>
  );
}

function QueueRow({
  job, position, selected, onToggleCheckbox, onRowClick, onContextMenu, onOpenMenuButton,
}: {
  job: QueueJob;
  position: number | null;
  selected: boolean;
  onToggleCheckbox: (shiftKey: boolean) => void;
  onRowClick: (e: React.MouseEvent) => void;
  onContextMenu: (e: React.MouseEvent) => void;
  onOpenMenuButton: (e: React.MouseEvent) => void;
}) {
  const running = job.status === 'running';
  const staged = job.status === 'staged';
  const active = running || job.status === 'queued' || staged;
  const estimate = active ? estimateText(job.estimate) : null;
  const showScenarioChip = Boolean(job.scenarioLabel && job.scenarioLabel !== job.label);
  const statusLabel =
    running ? 'Running'
      : position != null ? `Queue #${position}`
        : staged ? 'Queued (paused)'
          : job.status === 'done' ? 'Done'
            : job.status === 'error' ? 'Failed'
              : job.status === 'cancelled' ? 'Cancelled'
                : job.status;

  return (
    <div
      data-queue-row={job.id}
      className={`history-row queue-row${running ? ' is-running' : ''}${selected ? ' is-selected' : ''}`}
      onClick={onRowClick}
      onContextMenu={onContextMenu}
    >
      <div className="queue-row-main">
        <input
          type="checkbox"
          className="queue-row-check"
          aria-label={`Select ${job.label}`}
          checked={selected}
          onClick={(e) => {
            e.stopPropagation();
            onToggleCheckbox(e.shiftKey);
          }}
          onChange={() => undefined}
        />

        <span className={`queue-status queue-status--${job.status}`}>
          {running && <span className="topbar-spinner" />}
          {statusLabel}
        </span>

        <span className="history-row-name history-row-name--static queue-row-name" title={job.filename ?? job.label}>
          {job.label}
        </span>

        {job.startedAt ? (
          <RunTiming startedAt={job.startedAt} finishedAt={job.finishedAt} live={running} />
        ) : job.submittedAt && (
          <span className="history-row-time" title={`Submitted ${formatInstant(job.submittedAt)}`}>
            submitted {formatRelTime(job.submittedAt)}
          </span>
        )}
        {running && job.progress && <RunProgressStatus progress={job.progress} />}
        {estimate && <span className="history-row-time" title={estimate.title}>{estimate.text}</span>}
        {active && job.cores != null && (
          <span className="history-row-chip" title="CPU cores assigned to this solve">
            {job.cores} core{job.cores === 1 ? '' : 's'}
          </span>
        )}
        {job.solved && <span className="history-row-chip" title={`Solves: ${solvedText(job.solved)}`}>{job.solved.label}</span>}
        {job.snapshots != null && <span className="history-row-chip">{job.snapshots} snaps</span>}
        {job.snapshotWeight != null && <span className="history-row-chip">{job.snapshotWeight}h</span>}
        {showScenarioChip && <span className="history-row-chip">{job.scenarioLabel}</span>}
        {job.solver && <span className="history-row-chip">{job.solver}</span>}
        {job.chain && <span className="history-row-chip" title="An MT run makes the plans, then a rolling run follows them">MT to ST</span>}
        {job.rolling && <span className="history-row-chip">rolling</span>}
        {job.pathway && <span className="history-row-chip">pathway</span>}

        <span className="history-row-spacer" />

        <button
          type="button"
          className="queue-row-menu-btn"
          aria-label={`Actions for ${job.label}`}
          title="Actions (or right-click row)"
          onClick={onOpenMenuButton}
        >
          ⋮
        </button>
      </div>
      {job.status === 'error' && job.error && <p className="queue-error" role="alert">{job.error}</p>}
    </div>
  );
}
