/** Runs side by side: any number while Settings → Limits is blank, the user's number once it is set. */
import React from 'react';
import { afterEach, beforeEach, describe, expect, it, jest } from '@jest/globals';
import { SETTINGS_CONFIG } from 'app/constants';
import type { BackendRunMeta } from 'app/types';
import { mount, type Mounted } from 'app/testing/dom';
import { ComparisonPane } from './ComparisonPane';

jest.mock('app/charts/echarts/useEChart', () => ({ useEChart: () => ({ current: null }) }));

const NAMES = Array.from({ length: 8 }, (_, i) => `run${i}`);
const runs = NAMES.map((name) => ({ name, label: name })) as unknown as BackendRunMeta[];
let mounted: Mounted | null = null;
const realFetch = global.fetch;
beforeEach(() => {
  localStorage.clear();
  localStorage.setItem('ui:comparison:selected-runs', JSON.stringify(NAMES.slice(0, 7)));
  global.fetch = jest.fn(async () => ({ ok: true, json: async () => ({ items: [], total: 0, topics: [] }) })) as unknown as typeof fetch;
});
afterEach(async () => { await mounted?.unmount(); mounted = null; global.fetch = realFetch; });
const addButton = () => mounted!.container.querySelector<HTMLButtonElement>('.cmp-add-btn')!;

describe('ComparisonPane', () => {
  it('shows seven runs in a scrolling matrix and can still add one', async () => {
    mounted = await mount(<ComparisonPane currencySymbol="$" backendRuns={runs} activeRunName={null} />);
    expect(mounted.container.querySelectorAll('.cmp-col-head .cmp-col-label')).toHaveLength(7);
    expect(mounted.container.querySelector('.cmp-scroll')).not.toBeNull();
    expect(addButton().disabled).toBe(false);
  });

  it('stops at the limit and names the setting', async () => {
    localStorage.setItem(SETTINGS_CONFIG.storageKey, JSON.stringify({ limits: { limitCompareRuns: 7 } }));
    mounted = await mount(<ComparisonPane currencySymbol="$" backendRuns={runs} activeRunName={null} />);
    expect(addButton().disabled).toBe(true);
    expect(addButton().title).toContain('Settings → Limits');
  });
});
