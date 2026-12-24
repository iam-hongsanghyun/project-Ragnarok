import React from 'react';
import { describe, it, expect } from '@jest/globals';
import { renderToStaticMarkup } from 'react-dom/server';
import { QueueJob } from 'app/types';
import { QueueView } from './QueueView';

const noop = () => undefined;

function html(job: Partial<QueueJob>): string {
  return renderToStaticMarkup(
    <QueueView
      jobs={[{ id: 'j', label: 'case', status: 'running', submittedAt: '2026-12-15T10:00:00Z', startedAt: '2026-12-15T10:00:00Z', ...job }]}
      concurrency={1} cpuCount={8} onSetConcurrency={noop} onCancel={noop} onRerun={noop} onImport={noop} onDelete={noop}
    />,
  );
}

const estimate = { seconds: 720, lowSeconds: 600, highSeconds: 900, runs: 3 };

describe('QueueView progress', () => {
  it('interior point: phase, iteration, bar and past duration', () => {
    const out = html({ estimate, progress: { phase: 'solving', method: 'ipm', iteration: 24, error: 0.0112, fraction: 0.681, solveIndex: 1 } });
    expect(out).toContain('>Solving<');
    expect(out).toContain('iteration 24, error 1.1e-2');
    expect(out).toContain('aria-valuenow="68"');
    expect(out).toContain('similar runs took about 12m');
  });

  it('MILP: the gap, no bar and no time left', () => {
    const out = html({ progress: { phase: 'solving', method: 'mip', gap: 0.0053, solveIndex: 1 } });
    expect(out).toContain('gap 0.53%');
    expect(out).not.toMatch(/progressbar| left<|similar runs/);
  });

  it('rolling: window, bar and time left', () => {
    const out = html({ progress: { phase: 'solving', method: 'simplex', iteration: 120, fraction: 0.4, solveIndex: 5, solveCount: 10, remainingSeconds: 190 } });
    expect(out).toContain('Solving window 5 of 10');
    expect(out).toContain('aria-valuenow="40"');
    expect(out).toContain('about 3m left');
  });

  it('says why a run failed', () => {
    const error = 'The operating reserve could not be added, so the run was stopped rather than solved without it: boom';
    expect(html({ status: 'error', error })).toContain(error);
    expect(html({ status: 'done', error: null })).not.toContain('queue-error');
  });

  it('shows neither on a finished job, nor when a job reports nothing', () => {
    expect(html({ status: 'done', finishedAt: '2026-12-15T10:12:00Z', estimate, progress: null })).not.toMatch(/progressbar|similar runs/);
    expect(html({ progress: null, estimate: null })).not.toMatch(/progressbar|similar runs/);
  });
});
