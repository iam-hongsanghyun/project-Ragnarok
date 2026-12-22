/**
 * The run controls are stored under the project's name, not the one the screen shows, which follows the active scenario:
 * under another name the next start would leave out the run window and every run mode (reserve, day-ahead, ...).
 */
import React from 'react';
import { afterEach, beforeEach, expect, it, jest } from '@jest/globals';
import { getSessionFullModel } from './api/session';
import { loadSessionControls, saveSessionControls } from './logic/sessionStore';
import { mount, settle } from 'shared/testing/dom';
import { useSessionRestore } from './useSessionRestore';

jest.mock('./api/session');
jest.mock('./logic/sessionStore');

beforeEach(() => {
  jest.useFakeTimers();
  jest.mocked(getSessionFullModel).mockResolvedValue(null);
  jest.mocked(loadSessionControls).mockResolvedValue(null);
});
afterEach(() => { jest.useRealTimers(); });

it('stores the controls under the name of the project', async () => {
  function Probe({ filename }: { filename: string }) {
    useSessionRestore({
      workingModel: { userLoadedRef: { current: false }, setSessionBootChecked: () => undefined } as never,
      runControls: { captureCurrentScenario: () => null } as never,
      scenarios: { filename, projectNameRef: { current: 'live' } } as never, modelLoad: {} as never, setStatus: () => undefined,
    });
    return null;
  }
  const mounted = await mount(<Probe filename="live" />);
  await settle();
  await mounted.rerender(<Probe filename="Scenario-2_2030-01-07T00-00-00.xlsx" />);
  jest.advanceTimersByTime(1000);
  expect(jest.mocked(saveSessionControls)).toHaveBeenLastCalledWith(expect.objectContaining({ filename: 'live' }));
  await mounted.unmount();
});
