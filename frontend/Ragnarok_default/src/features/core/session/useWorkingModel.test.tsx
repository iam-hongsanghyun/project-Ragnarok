/** A screen that syncs as it opens must not send the empty default model before the project of the session has been read: that emptied the project. */
import React from 'react';
import { act } from 'react';
import { expect, it, jest } from '@jest/globals';
import type { WorkbookModel } from 'lib/types';
import { createEmptyWorkbook } from 'lib/workbook/workbook';
import { mount, settle } from 'shared/testing/dom';
import { putStaticModel } from './api/session';
import { useWorkingModel, type WorkingModel } from './useWorkingModel';

jest.mock('./api/session');
jest.mock('shared/components/Toast', () => ({ useToast: () => ({ showToast: () => undefined }) }));
// jsdom has none.
globalThis.structuredClone ??= ((value: unknown) => JSON.parse(JSON.stringify(value))) as typeof structuredClone;

it('holds a sync back until the model of the session is on the screen', async () => {
  jest.mocked(putStaticModel).mockResolvedValue({} as never);
  let working: WorkingModel | null = null;
  function Probe() {
    working = useWorkingModel({ settings: { dateFormat: 'iso' } as never, tab: 'Chain' });
    return null;
  }
  const mounted = await mount(<Probe />);
  let sent = false;
  void working!.handleSessionSync().then(() => { sent = true; }); // the screen opens before the boot check
  await settle();
  expect(putStaticModel).not.toHaveBeenCalled();
  const adopted: WorkbookModel = { ...createEmptyWorkbook(), buses: [{ name: 'North' }] };
  await act(async () => { working!.setModel(adopted); });
  await act(async () => { working!.setSessionBootChecked(true); });
  await settle();
  expect(sent).toBe(true);
  expect(jest.mocked(putStaticModel).mock.calls.map(([m]) => m.buses)).toEqual([[{ name: 'North' }]]);
  await mounted.unmount();
});
