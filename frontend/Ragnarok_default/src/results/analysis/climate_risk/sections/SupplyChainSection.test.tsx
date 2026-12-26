/** Supply chain: the result shows its unit, 'per year', the assumption and an asset that could not be placed. */
import React from 'react';
import { afterEach, beforeEach, describe, expect, it, jest } from '@jest/globals';
import { RUN_POLLING } from 'app/constants';
import type { PhysicalRiskSectionProps } from 'results/analysis/climate_risk/logic/types';
import { ToastProvider } from 'app/components/Toast';
import { button, click, mount, settle, type Mounted } from 'app/testing/dom';
import { SupplyChainSection } from './SupplyChainSection';

// The chart library is an ES module jest does not transform; the table and KPIs are what is tested.
jest.mock('../RiskBarChart', () => ({ RiskBarChart: () => null }));

const result = {
  kind: 'supply-chain', status: 'ok', mriot: 'WIOD16 2010', currency: 'KRW', unit: 'KRW per year',
  assumption: 'One unit of physical damage is taken as one unit of lost final demand.',
  totalDirect: 1000, directPropagated: 800, totalIndirect: 1200, amplification: 1.5,
  bySector: [{ sector: 'Basic metals', indirect: 1200 }], detail: 'Left out of the indirect loss: P3.',
};

let mounted: Mounted | null = null;
const realFetch = globalThis.fetch;
beforeEach(() => {
  jest.useFakeTimers();
  globalThis.fetch = jest.fn(async () => ({
    ok: true, status: 200, json: async () => ({ id: 'r', status: 'done', result }), text: async () => '',
  })) as unknown as typeof fetch;
});
afterEach(async () => { await mounted?.unmount(); mounted = null; globalThis.fetch = realFetch; jest.useRealTimers(); });

describe('SupplyChainSection', () => {
  it('states the unit, the assumption and the part placed in the table', async () => {
    const portfolio = { sessionId: 's', currency: 'KRW', assets: [{ id: 'a' }] } as unknown as PhysicalRiskSectionProps['portfolio'];
    mounted = await mount(<ToastProvider><SupplyChainSection {...({ portfolio, currencySymbol: '₩' } as PhysicalRiskSectionProps)} /></ToastProvider>);
    await click(button(mounted.container, 'Run supply-chain'));
    jest.advanceTimersByTime(RUN_POLLING.initialDelayMs);
    await settle();
    const text = mounted.container.textContent ?? '';
    for (const part of ['All losses in KRW per year', result.assumption, 'Direct loss per year', 'Indirect loss per year',
      'Of it, placed in the table', '₩800', '1.50x', 'Indirect loss (KRW per year)', result.detail]) {
      expect(text).toContain(part);
    }
  });
});
