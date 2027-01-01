/** The Running chip: every run by name, one cancelled after one question, and nothing when the question is answered with no. */
import React from 'react';
import { afterEach, expect, it, jest } from '@jest/globals';
import type { QueueJob } from 'app/types';
import { DialogProvider } from 'app/components/Dialog';
import { ToastProvider } from 'app/components/Toast';
import { button, click, mount, stubFetch, type Mounted } from 'app/testing/dom';
import type { MarketRun } from 'structure/stages/market_clock/api';
import { RunningMenu } from './RunningMenu';

const realFetch = globalThis.fetch;
let mounted: Mounted | null = null;
afterEach(async () => { await mounted?.unmount(); mounted = null; globalThis.fetch = realFetch; });

const job = (id: string, label: string, status: QueueJob['status']): QueueJob => ({ id, label, status, submittedAt: '' });
const cancelOf = (c: HTMLElement, id: string) => c.querySelector(`[data-running="${id}"] button`);

it('lists the runs and cancels the one that is confirmed', async () => {
  const calls = stubFetch(() => ({ json: {} }));
  const onCancel = jest.fn<(id: string) => void>();
  const company = { run: 'sim1', title: 'Simulation', status: 'running', done: 1, steps: 4 } as MarketRun;
  mounted = await mount(
    <ToastProvider><DialogProvider>
      <RunningMenu jobs={[job('a', 'First', 'running'), job('b', 'Second', 'queued')]} companies={[company]} onCancel={onCancel} onCompaniesChanged={() => {}} onOpenQueue={() => {}} />
    </DialogProvider></ToastProvider>,
  );
  const c = document.body;
  await click(button(c, /Running \(3\)/));
  await click(cancelOf(c, 'b'));
  await click(button(c, 'Keep it'));
  expect(onCancel).not.toHaveBeenCalled();
  await click(cancelOf(c, 'b'));
  await click(button(c, 'Cancel run'));
  expect(onCancel.mock.calls).toEqual([['b']]);
  await click(cancelOf(c, 'sim1'));
  await click(button(c, 'Stop it'));
  expect(calls.map((call) => call.url)).toEqual([expect.stringContaining('/api/market/runs/sim1/stop')]);
});
