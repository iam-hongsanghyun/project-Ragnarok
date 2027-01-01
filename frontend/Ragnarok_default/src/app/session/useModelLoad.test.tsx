/**
 * Reading the session's model back after the server wrote it: the project's name and the run window stay as they are.
 */
import React from 'react';
import { afterEach, beforeEach, describe, expect, it, jest } from '@jest/globals';
import { withoutAppStateSheet } from 'app/project_settings/logic/appState';
import { getSessionFullModel, getSessionMeta } from './api/session';
import { mount, settle, type Mounted } from 'app/testing/dom';
import { useModelRestore } from 'app/run_settings/useModelRestore';
import { useModelLoad, type ModelLoad } from './useModelLoad';

jest.mock('./api/session');
jest.mock('app/project_settings/logic/settingProblems');
jest.mock('app/project_settings/logic/appState');
jest.mock('app/components/Dialog', () => ({ useDialog: () => ({ alert: async () => undefined }) }));

type Setters = Record<string, ReturnType<typeof jest.fn>>;
/** A hook's result: the values given, and a recording function for everything else. */
const stub = (values: Record<string, unknown>, calls: Setters): never => new Proxy(values, {
  get: (target, key: string) => (key in target ? target[key] : (/^(set|apply|clear|track|refresh)/.test(key) ? (calls[key] ??= jest.fn()) : undefined)),
}) as never;

const snapshots = Array.from({ length: 72 }, (_, h) => ({ snapshot: new Date(Date.UTC(2030, 0, 7, h)).toISOString().slice(0, 19) }));
let calls: Setters;
let load: ModelLoad;
const projectNameRef = { current: '' };
let mounted: Mounted | null = null;

beforeEach(async () => {
  calls = {};
  jest.mocked(getSessionFullModel).mockResolvedValue({ snapshots } as never);
  jest.mocked(withoutAppStateSheet).mockImplementation((model) => model);
  jest.mocked(getSessionMeta).mockResolvedValue({ filename: 'my project' } as never);
  const settings = { dateFormat: 'auto', discountRate: 0.05, enableLoadShedding: true, loadSheddingCost: 1000 } as never;
  function Probe() {
    const restore = useModelRestore({
      runControls: stub({ maxSnapshots: 72, snapshotEnd: 48, snapshotWeight: 1, constraints: [], carbonPriceSchedule: [] }, calls),
      scenarios: stub({ loadedScenarioLabelRef: { current: null }, projectNameRef }, calls), shownRun: stub({}, calls), settings,
    });
    load = useModelLoad({ workingModel: stub({ userLoadedRef: { current: true } }, calls), restore, settings });
    return null;
  }
  mounted = await mount(<Probe />);
});
afterEach(async () => { await mounted?.unmount(); mounted = null; });

describe('useModelLoad', () => {
  it('keeps the run window, the name and the shown result after a section saved its rows on the server', async () => {
    await load.refreshStaticFromSession();
    await settle();
    expect(calls.setModel).toHaveBeenCalled();
    expect(calls.setSnapshotEnd).toHaveBeenLastCalledWith(48);
    expect(calls.setFilename).not.toHaveBeenCalled();
    expect(calls.setResults).not.toHaveBeenCalled();
  });

  it('takes the name of the session it reads, not a new one', async () => {
    await load.reloadSessionModel();
    await settle();
    expect(calls.setFilename).toHaveBeenLastCalledWith('my project');
    expect(projectNameRef.current).toBe('my project');
  });

  it('keeps the name the session holds the project under when a file with another name is opened', async () => {
    load.resetForNewModel({ snapshots } as never, 'copy of it.xlsx', { pushToSession: false });
    await settle();
    expect(calls.setFilename).toHaveBeenLastCalledWith('copy of it.xlsx');
    expect(projectNameRef.current).toBe('my project');
  });
});
