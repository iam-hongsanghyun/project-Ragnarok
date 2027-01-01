/** Settings saved by an older version. */
import React from 'react';
import { expect, it, jest } from '@jest/globals';
import { SETTINGS_CONFIG } from 'app/constants';
import { mount } from 'app/testing/dom';
import { useSettings } from 'app/project_settings/useSettings';
import type { AppSettings } from 'app/project_settings/logic/types';

it('the module switches of an older project are ignored without a warning, the rest is kept', async () => {
  const warned = [jest.spyOn(console, 'warn'), jest.spyOn(console, 'error')];
  localStorage.setItem(SETTINGS_CONFIG.storageKey, JSON.stringify({ enabledModules: 'Data', seenModules: 'Data,P2X', currencyCode: 'KRW' }));
  let settings: AppSettings | null = null;
  function Probe() { [settings] = useSettings(); return null; }
  const mounted = await mount(<Probe />);
  expect(settings).toMatchObject({ currencyCode: 'KRW', currencySymbol: '₩' });
  expect(settings).not.toHaveProperty('enabledModules');
  expect(settings).not.toHaveProperty('seenModules');
  for (const spy of warned) { expect(spy).not.toHaveBeenCalled(); spy.mockRestore(); }
  await mounted.unmount();
});
