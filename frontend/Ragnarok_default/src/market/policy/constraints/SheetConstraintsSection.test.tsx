/** The hourly group limits are asked for only when the session holds their sheet. */
import React, { act } from 'react';
import { createRoot } from 'react-dom/client';
import { describe, expect, jest, test } from '@jest/globals';
import type { WorkbookModel } from 'app/types';
import { SheetConstraintsSection } from './SheetConstraintsSection';

const mockStats = jest.fn(async (_sheet: string) => ({ columns: [] }));
const mockSheets: { name: string }[] = [];
jest.mock('app/register/register', () => ({ use: () => (sheet: string) => mockStats(sheet) }));
jest.mock('app/session/api/session', () => ({ getSessionMeta: async () => ({ sheets: mockSheets }) }));
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const show = async (): Promise<string> => {
  const host = document.createElement('div');
  const root = createRoot(host);
  await act(async () => { root.render(<SheetConstraintsSection model={{} as WorkbookModel} />); });
  const text = host.textContent ?? '';
  act(() => root.unmount());
  return text;
};

describe('sheet constraints', () => {
  test('a model without the sheets asks for nothing', async () => {
    expect(await show()).toContain('No hourly floor or cap in this model.');
    expect(mockStats).not.toHaveBeenCalled();
  });

  test('only the sheet that is there is asked for', async () => {
    mockSheets.push({ name: 'RAGNAROK_CarrierOutputCap' });
    await show();
    expect(mockStats.mock.calls).toEqual([['RAGNAROK_CarrierOutputCap']]);
  });
});
