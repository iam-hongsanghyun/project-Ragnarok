/** A run mode switched on alone reaches the settings of the next run. A mode missing from the dependencies of `captureCurrentScenario` fails here. */
import React, { act } from 'react';
import { afterEach, describe, expect, it, jest } from '@jest/globals';
import type { AppSettings } from 'app/project_settings/logic/types';
import { mount, type Mounted } from 'app/testing/dom';
import { useRunControls } from './useRunControls';

jest.mock('app/components/Toast', () => ({ useToast: () => mockToast }));
const mockToast = { showToast: () => undefined };
const SETTINGS = { discountRate: 0, enableLoadShedding: false, loadSheddingCost: 0 } as AppSettings;
const noUpdate = () => undefined;

let mounted: Mounted | null = null;
afterEach(async () => { await mounted?.unmount(); mounted = null; });

describe('useRunControls', () => {
  it('every mode that is switched on alone is in the captured settings', async () => {
    let controls = {} as ReturnType<typeof useRunControls>;
    function Host() { controls = useRunControls({ settings: SETTINGS, updateSettings: noUpdate }); return null; }
    mounted = await mount(<Host />);
    const names = Object.keys(controls).filter((k) => /Config$/.test(k) && !/^set/.test(k) && 'enabled' in (controls as unknown as Record<string, object>)[k]);
    expect(names).toContain('procurementConfig');
    for (const name of names) {
      const all = controls as unknown as Record<string, unknown>;
      const set = all[`set${name[0].toUpperCase()}${name.slice(1)}`] as (v: object) => void;
      const before = (all[name] as { enabled: boolean }).enabled;
      await act(async () => { set({ ...(all[name] as object), enabled: !before }); });
      const taken = controls.captureCurrentScenario() as unknown as Record<string, { enabled: boolean }>;
      expect([name, taken[name === 'sclopfConfig' ? 'securityConstrainedConfig' : name].enabled]).toEqual([name, !before]);
    }
  });
});
