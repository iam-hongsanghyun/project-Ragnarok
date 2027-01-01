/** The stored runs and those at work: open, stop, continue, delete. */
import React from 'react';
import { isActive, type MarketRun, type RunStatus } from 'app/market_cards/api';

const STATUS: Record<RunStatus, string> = {
  new: 'Starting', queued: 'Waiting for the run before it', starting: 'Starting', running: 'Running', stopping: 'Stopping after this step', stopped: 'Stopped',
  interrupted: 'Interrupted', failed: 'Failed', done: 'Done',
};

interface Props {
  runs: readonly MarketRun[]; open: string | null; busy: boolean; onOpen: (run: string) => void;
  onStop: (run: string) => void; onContinue: (run: string) => void; onDelete: (run: MarketRun) => void;
}

export function RunList({ runs, open, busy, onOpen, onStop, onContinue, onDelete }: Props) {
  return (
    <table className="msim-table">
      <thead><tr><th>Run</th><th>Started</th><th>Stages</th><th>Policy set</th><th>Status</th><th>Steps</th><th /></tr></thead>
      <tbody>
        {runs.map((r) => (
          <tr key={r.run} className={r.run === open ? 'is-open' : undefined}>
            <td><button type="button" className="msim-link" onClick={() => onOpen(r.run)}>{r.title || r.run}</button></td>
            <td>{r.created.replace(' ', 'T').slice(0, 16)}</td>
            <td>{r.stages.join(', ')}</td>
            <td>{r.settings.policy || 'none'}</td>
            <td>{STATUS[r.status]}</td>
            <td><progress value={r.done} max={r.steps} aria-label={`Steps of ${r.title || r.run}`} /> {r.done} of {r.steps}{r.last ? `, ${r.last.start.slice(0, 10)}` : ''}</td>
            <td className="msim-actions">
              {isActive(r.status)
                ? <button type="button" className="ghost-button sm" disabled={busy || r.status === 'stopping'} onClick={() => onStop(r.run)}>Stop</button>
                : <>
                  {r.status !== 'done' && <button type="button" className="ghost-button sm" disabled={busy} onClick={() => onContinue(r.run)}>Continue</button>}
                  <button type="button" className="ghost-button sm" disabled={busy} onClick={() => onDelete(r)}>Delete</button>
                </>}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
