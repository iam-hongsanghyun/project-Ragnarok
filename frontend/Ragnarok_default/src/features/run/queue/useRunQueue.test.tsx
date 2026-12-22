/** The note that a run waits goes away when the run has finished or failed. */
import React, { act } from 'react';
import { afterEach, beforeEach, expect, it, jest } from '@jest/globals';
import { mount, settle } from 'shared/testing/dom';
import { useRunQueue, type RunQueue } from './useRunQueue';

jest.mock('shared/hooks/useServerChange', () => ({ useServerChange: () => undefined }));
jest.mock('shared/components/Toast', () => {
  const toast = { showToast: () => undefined };
  return { useToast: () => toast };
});

let status = 'running';
const realFetch = global.fetch;
beforeEach(() => {
  status = 'running';
  global.fetch = (async () => ({ ok: true, json: async () => ({ jobs: [{ id: 'a', label: 'Run', status, error: 'no solution' }] }) })) as never;
});
afterEach(() => { global.fetch = realFetch; });

it.each(['done', 'error'])('clears the note when the run ends with %s', async (end) => {
  let queue!: RunQueue;
  let shown = '';
  const args = {
    workingModel: {}, runControls: {}, modelLoad: {}, storedRuns: { refreshBackendRuns: async () => undefined },
    settings: { queuePollSeconds: 1000 }, updateSettings: () => undefined, setTab: () => undefined,
  };
  function Probe() {
    const [note, setStatus] = React.useState("Run queued. You'll be notified when it finishes.");
    shown = note;
    queue = useRunQueue({ ...args, setStatus } as never);
    return null;
  }
  const mounted = await mount(<Probe />);
  await settle();
  expect(shown).toContain('Run queued');
  status = end;
  await act(async () => { await queue.refreshQueue(); });
  await settle();
  expect(shown).toBe('');
  await mounted.unmount();
});
