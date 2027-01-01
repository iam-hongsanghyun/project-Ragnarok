/**
 * The Running chip of the top bar: what runs or waits, by name, each with its own Cancel. A simulation of companies runs beside the queue
 * and is in the list too.
 */
import React, { useCallback, useEffect, useRef, useState } from 'react';
import type { QueueJob } from 'app/types';
import { useDialog } from 'app/components/Dialog';
import { useToast } from 'app/components/Toast';
import { useServerChange } from 'app/hooks/useServerChange';
import { isActive, type MarketRun } from 'app/market_cards/api';
import { solvedText } from 'app/utils/solved';
import { use } from 'app/register/register';

const listRuns = use('stages.listRuns');
const stopRun = use('stages.stopRun');

/** The simulations of companies that run now. */
export function useCompanyRuns(pollMs: number): { runs: MarketRun[]; refresh: () => Promise<void> } {
  const [runs, setRuns] = useState<MarketRun[]>([]);
  const refresh = useCallback(async () => {
    try { setRuns((await listRuns()).filter((r) => isActive(r.status))); } catch { setRuns([]); /* the function is off or gone: none runs */ }
  }, []);
  const active = runs.length > 0;
  useEffect(() => {
    void refresh();
    const timer = setInterval(() => void refresh(), active ? pollMs : Math.max(15000, pollMs));
    return () => clearInterval(timer);
  }, [refresh, active, pollMs]);
  useServerChange(['market'], () => { void refresh(); });
  return { runs, refresh };
}

export function RunningMenu({ jobs, companies, onCancel, onCompaniesChanged, onOpenQueue }: {
  /** Runs of the queue that wait or run. */
  jobs: readonly QueueJob[];
  companies: readonly MarketRun[];
  onCancel: (id: string) => Promise<void> | void;
  onCompaniesChanged: () => void;
  onOpenQueue: () => void;
}) {
  const [open, setOpen] = useState(false);
  /** The bar wraps in a narrow window and the chip is then on the left: the list opens to the side that has room. */
  const [toRight, setToRight] = useState(false);
  const box = useRef<HTMLDivElement | null>(null);
  const { confirm } = useDialog();
  const { showToast } = useToast();
  const count = jobs.length + companies.length;

  useEffect(() => {
    if (!open) return undefined;
    const outside = (e: MouseEvent) => { if (!box.current?.contains(e.target as Node)) setOpen(false); };
    const escape = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(false); };
    window.addEventListener('mousedown', outside);
    window.addEventListener('keydown', escape);
    return () => { window.removeEventListener('mousedown', outside); window.removeEventListener('keydown', escape); };
  }, [open]);

  if (count === 0) return null;
  const running = companies.length > 0 || jobs.some((j) => j.status === 'running');

  const cancelJob = async (job: QueueJob) => {
    const text = job.status === 'running'
      ? `Cancel "${job.label}"? What it has solved so far is not kept.`
      : `Take "${job.label}" out of the queue? It has not started.`;
    if (!(await confirm(text, { title: 'Cancel run', confirmText: 'Cancel run', cancelText: 'Keep it', danger: true }))) return;
    await onCancel(job.id);
  };
  const stopCompanies = async (run: MarketRun) => {
    if (!(await confirm(`Stop "${run.title || run.run}"? The steps that are done stay, and it can go on later in Structure > Stages > Actor market.`, {
      title: 'Cancel run', confirmText: 'Stop it', cancelText: 'Keep it', danger: true,
    }))) return;
    try { await stopRun(run.run); } catch (e) { showToast(e instanceof Error ? e.message : 'The simulation could not be stopped.', 'error'); }
    onCompaniesChanged();
  };

  return (
    <div className="running-menu" ref={box}>
      <button
        type="button" className="tb-btn topbar-queue" aria-haspopup="true" aria-expanded={open} data-tour="running-chip"
        onClick={(e) => {
          const at = e.currentTarget.getBoundingClientRect();
          setToRight(at.left + at.right < window.innerWidth);
          setOpen((v) => !v);
        }}
        title="Show the runs that wait or run, and cancel one"
      >
        <span className="topbar-spinner" />
        {running ? 'Running' : 'Queued'} ({count})
      </button>
      {open && (
        <div className={`running-menu-list${toRight ? ' running-menu-list--right' : ''}`} role="group" aria-label="Runs that wait or run">
          {jobs.map((job) => (
            <div key={job.id} className="running-menu-row" data-running={job.id}>
              <span className="running-menu-name" title={job.solved ? solvedText(job.solved) : undefined}>
                <b>{job.label}</b>
                {job.solved && <span>{job.solved.label}</span>}
              </span>
              <span className="running-menu-state">{job.status === 'running' ? 'running' : 'waiting'}</span>
              <button type="button" className="tb-btn" aria-label={`Cancel ${job.label}`} onClick={() => void cancelJob(job)}>Cancel</button>
            </div>
          ))}
          {companies.map((run) => (
            <div key={run.run} className="running-menu-row" data-running={run.run}>
              <span className="running-menu-name"><b>{run.title || run.run}</b><span>Simulation of companies</span></span>
              <span className="running-menu-state">{run.status === 'stopping' ? 'stopping' : `${run.done} of ${run.steps} steps`}</span>
              <button type="button" className="tb-btn" aria-label={`Cancel ${run.title || run.run}`} disabled={run.status === 'stopping'} onClick={() => void stopCompanies(run)}>Cancel</button>
            </div>
          ))}
          <button type="button" className="link-button" onClick={() => { setOpen(false); onOpenQueue(); }}>Open the queue</button>
        </div>
      )}
    </div>
  );
}
