/** Settings → Calculation: empty = the default in grey; a changed number is kept with the settings and read by the module; clearing removes it. */
import React from 'react';
import { afterEach, beforeEach, expect, it } from '@jest/globals';
import { readModuleConfig, withConfigValue } from 'app/project_settings/logic/moduleConfigs';
import { useSettings } from 'app/project_settings/useSettings';
import { setValue, mount, type Mounted } from 'app/testing/dom';
import { CalculationSection } from './Calculation';

function Host() {
  const [settings, update] = useSettings();
  return <CalculationSection moduleConfigs={settings} onModuleConfigChange={(key, v) => update({ [key]: v } as Partial<typeof settings>)} />;
}

let mounted: Mounted | null = null;
beforeEach(() => localStorage.clear());
afterEach(async () => { await mounted?.unmount(); mounted = null; });
const box = (name: string) => mounted!.container.querySelector<HTMLInputElement>(`#mc-${name}`)!;

it('keeps a changed number, shows it after a reload and goes back to the default when cleared', async () => {
  mounted = await mount(<Host />);
  expect([box('worstN').value, box('worstN').placeholder]).toEqual(['', '100']);
  await setValue(box('worstN'), '7');
  expect(readModuleConfig('sitingScreeningConfig')).toMatchObject({ worstN: 7, maxLagHours: 48 });
  await mounted.unmount();
  mounted = await mount(<Host />);
  expect(box('worstN').value).toBe('7');
  await setValue(box('worstN'), '');
  expect(readModuleConfig('sitingScreeningConfig').worstN).toBe(100);
});

it('stores nothing for a value that is the default', () => {
  expect(withConfigValue('networkConfig', { xTol: 1e-4 }, 'slackWeights', 'p_set')).toEqual({ xTol: 1e-4 });
});
