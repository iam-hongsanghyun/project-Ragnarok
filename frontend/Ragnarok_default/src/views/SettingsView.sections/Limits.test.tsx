/** Settings → Limits: blank by default, a number is kept in the saved settings, and clearing the box removes it. */
import React from 'react';
import { afterEach, beforeEach, describe, expect, it } from '@jest/globals';
import { SETTINGS_CONFIG } from 'lib/constants';
import { headOf, LIMIT_FIELDS, readLimit, withLimit } from 'features/core/settings/logic/limits';
import { useSettings } from 'features/core/settings/useSettings';
import { setValue, mount, type Mounted } from '../../shared/testing/dom';
import { LimitsSection } from './Limits';

function Host() {
  const [settings, update] = useSettings();
  return <LimitsSection limits={settings.limits} onLimitsChange={(limits) => update({ limits })} />;
}

let mounted: Mounted | null = null;
beforeEach(() => localStorage.clear());
afterEach(async () => { await mounted?.unmount(); mounted = null; });
const box = (key: string) => mounted!.container.querySelector<HTMLInputElement>(`#rs-${key}`)!;

describe('LimitsSection', () => {
  it('starts with every box blank and none of them bounded above', async () => {
    mounted = await mount(<Host />);
    for (const f of LIMIT_FIELDS) {
      expect(box(f.key).value).toBe('');
      expect(box(f.key).hasAttribute('max')).toBe(false);
      expect(readLimit(f.key)).toBeNull();
    }
  });

  it('saves a number with the settings, shows it again after a reload, and forgets it when cleared', async () => {
    mounted = await mount(<Host />);
    await setValue(box('limitCompareRuns'), '8');
    expect(JSON.parse(localStorage.getItem(SETTINGS_CONFIG.storageKey)!).limits).toEqual({ limitCompareRuns: 8 });
    expect(readLimit('limitCompareRuns')).toBe(8);
    await mounted.unmount();
    mounted = await mount(<Host />);
    expect(box('limitCompareRuns').value).toBe('8');
    await setValue(box('limitCompareRuns'), '');
    expect(readLimit('limitCompareRuns')).toBeNull();
  });

  it('draws every series while blank, and names the setting when it cuts', () => {
    const rows = Array.from({ length: 40 }, (_, i) => i);
    expect(headOf(rows, 'limitChartSeries', 'buses')).toEqual({ shown: rows, note: '' });
    localStorage.setItem(SETTINGS_CONFIG.storageKey, JSON.stringify({ limits: { limitChartSeries: 3 } }));
    const cut = headOf(rows, 'limitChartSeries', 'buses');
    expect(cut.shown).toEqual([0, 1, 2]);
    expect(cut.note).toContain('3 of 40 buses: Settings > Limits > Series in one chart');
  });

  it('treats 0 as no limit', () => {
    expect(withLimit({ limitEssSteps: 5 }, 'limitEssSteps', 0)).toEqual({});
  });
});
