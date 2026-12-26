import React from 'react';
import { act } from 'react';
import { afterEach, describe, it, expect, jest } from '@jest/globals';
import { renderToStaticMarkup } from 'react-dom/server';
import { click, mount, type Mounted } from 'app/testing/dom';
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

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
});

function contextMenu(el: Element | null) {
  if (!el) throw new Error('element missing for contextmenu');
  act(() => {
    el.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true, clientX: 120, clientY: 160 }));
  });
}

describe('QueueView right-click & batch actions', () => {
  const sampleJobs: QueueJob[] = [
    { id: 'r1', label: 'running-case', status: 'running', submittedAt: '2026-12-23T07:00:00Z', startedAt: '2026-12-23T07:01:00Z' },
    { id: 'd1', label: '11th_plan-smp_2035_free', scenarioLabel: '11th_plan-smp_2035_free', status: 'done', submittedAt: '2026-12-23T07:55:00Z', startedAt: '2026-12-23T07:55:00Z', finishedAt: '2026-12-23T08:08:00Z' },
    { id: 'd2', label: '11th_plan-smp_2040_free', status: 'done', submittedAt: '2026-12-23T08:09:00Z', startedAt: '2026-12-23T08:09:00Z', finishedAt: '2026-12-23T08:33:00Z' },
  ];

  it('opens a single-row right-click menu without inline button wrapping and suppresses duplicate scenario chip', async () => {
    const onRerun = jest.fn();
    const onImport = jest.fn();
    const onDelete = jest.fn();
    mounted = await mount(
      <QueueView
        jobs={sampleJobs}
        concurrency={2}
        cpuCount={8}
        onSetConcurrency={noop}
        onCancel={noop}
        onRerun={onRerun}
        onImport={onImport}
        onDelete={onDelete}
      />,
    );

    // Inline Rerun/Import/Delete buttons are gone; menu is initially closed.
    expect(document.querySelector('[role="menu"]')).toBeNull();
    const rowD1 = document.querySelector('[data-queue-row="d1"]')!;
    // Duplicate scenarioLabel matching label is not repeated as a chip.
    const chipTexts = Array.from(rowD1.querySelectorAll('.history-row-chip')).map((c) => c.textContent?.trim());
    expect(chipTexts).not.toContain('11th_plan-smp_2035_free');

    // Right-clicking d1 selects it and exposes Rerun, Import project, Delete.
    contextMenu(rowD1);
    const items = Array.from(document.querySelectorAll('[role="menuitem"]')).map((el) => el.textContent?.trim());
    expect(items).toEqual(['Rerun', 'Import project', 'Delete']);

    await click(document.querySelectorAll('[role="menuitem"]')[1]);
    expect(onImport).toHaveBeenCalledWith('d1');
    expect(document.querySelector('[role="menu"]')).toBeNull();
  });

  it('supports multi-select + right-click batch actions across mixed statuses', async () => {
    const onCancel = jest.fn();
    const onRerun = jest.fn();
    const onDelete = jest.fn();
    mounted = await mount(
      <QueueView
        jobs={sampleJobs}
        concurrency={2}
        cpuCount={8}
        onSetConcurrency={noop}
        onCancel={onCancel}
        onRerun={onRerun}
        onImport={noop}
        onDelete={onDelete}
      />,
    );

    // Select all 3 rows (1 running + 2 done), then right-click one selected row.
    await click(document.querySelector('[data-queue-select-all]'));
    contextMenu(document.querySelector('[data-queue-row="d2"]'));

    const menuItems = Array.from(document.querySelectorAll('[role="menuitem"]'));
    expect(menuItems.map((el) => el.textContent?.trim())).toEqual([
      'Rerun (2)',
      'Cancel (1)',
      'Delete (3)',
    ]);

    // Trigger batch Rerun (applies only to the 2 done rows).
    await click(menuItems[0]);
    expect(onRerun).toHaveBeenCalledTimes(2);
    expect(onRerun).toHaveBeenCalledWith('d1');
    expect(onRerun).toHaveBeenCalledWith('d2');

    // Re-open menu and trigger batch Delete for all 3 rows.
    contextMenu(document.querySelector('[data-queue-row="r1"]'));
    const deleteItem = Array.from(document.querySelectorAll('[role="menuitem"]')).find((el) => el.textContent?.includes('Delete'));
    await click(deleteItem!);
    expect(onDelete).toHaveBeenCalledTimes(3);
    expect(onDelete).toHaveBeenCalledWith('r1');
    expect(onDelete).toHaveBeenCalledWith('d1');
    expect(onDelete).toHaveBeenCalledWith('d2');
  });
});
