/** A physical-risk run without numbers: every place that would show them says why. */
import { expect, jest, test } from '@jest/globals';
import React from 'react';
import { ToastProvider } from 'app/components/Toast';
import { button, click, mount, settle, stubFetch } from 'app/testing/dom';
import { Run } from 'results/analysis/climate_risk/logic/types';
import { PhysicalRiskSubTab, PhysicalRiskView } from './PhysicalRiskView';
import { FinanceSection } from './sections/FinanceSection';
import { MapSection } from './sections/MapSection';
import { ResultsSection } from './sections/ResultsSection';

jest.mock('./AssetRiskMap', () => ({ AssetRiskMap: () => null }));
jest.mock('app/charts/echarts/useEChart', () => ({ useEChart: () => ({ current: null }) }));

const REASON = 'Not computed: CLIMADA is not installed. Install it with scripts/setup_climada_worker.ps1';
const PORTFOLIO = {
  sessionId: 's1', currency: 'USD',
  assets: [{ id: 'a', name: 'gasCC', kind: 'generator', lat: 1, lon: 2, value: 10, vulnerabilityClass: 'grid', carrier: 'gas' }],
  scenario: {},
} as never;
const FAILED: Run = { id: 'r', status: 'error', result: null, error: REASON };
const PARTIAL: Run = {
  id: 'r',
  status: 'done',
  result: {
    currency: 'USD',
    detail: 'Not modelled: hail.',
    perils: [
      { peril: 'wildfire', perAsset: [{ assetId: 'a', eai: 5 }], aaiAgg: 5, freqCurve: { returnPeriods: [], losses: [] }, deltaPct: null, detail: null },
      { peril: 'hail', perAsset: [], aaiAgg: null, freqCurve: { returnPeriods: [], losses: [] }, deltaPct: null, detail: 'failed: hazard file missing' },
    ],
  },
};
const props = { portfolio: PORTFOLIO, onPortfolioChange: () => {}, libraries: null, currencySymbol: '$' };

test('a reopened session says why a saved run has no result, until it is run again', async () => {
  localStorage.setItem('ui:physical-risk-session-id', JSON.stringify('s1'));
  stubFetch((url) => {
    if (url.endsWith('/report')) return { json: { errors: { forecast: 'saved run held placeholder numbers. Run it again.' } } };
    if (url.endsWith('/libraries')) return { json: { perils: [], vulnerabilityClasses: [] } };
    if (url.endsWith('/run')) return { json: { id: 'r', status: 'queued' } };
    return { json: PORTFOLIO };
  });
  const view = (tab: PhysicalRiskSubTab) => (
    <ToastProvider><PhysicalRiskView currencySymbol="$" subTab={tab} onSubTabChange={() => {}} /></ToastProvider>
  );
  const { container, rerender } = await mount(view('Forecast'));
  await settle(); await settle();
  expect(container.textContent).toContain('Last saved run: saved run held placeholder numbers. Run it again.');
  await rerender(view('SupplyChain'));
  expect(container.textContent).not.toContain('placeholder');
  await rerender(view('Forecast'));
  await click(button(container, 'Run forecast'));
  expect(container.textContent).not.toContain('placeholder');
});

test('a failed peril shows its reason and no money', async () => {
  const { container } = await mount(
    <ResultsSection currencySymbol="$" portfolio={PORTFOLIO} libraries={null} run={PARTIAL} submitting={false} onRun={() => {}} />,
  );
  expect(container.textContent).toContain('Not modelled. The damage is unknown, not zero.');
  expect(container.textContent).toContain('hazard file missing');
  expect(container.textContent).not.toContain('$0');
});

test('results, map and finance show the reason of a failed run', async () => {
  const libraries = { perils: [], vulnerabilityClasses: [], financeChannels: { reference: { ratingMethods: {} } } };
  stubFetch((url) => ({ json: url.endsWith('/libraries') ? libraries : PORTFOLIO }));
  for (const section of [
    <ResultsSection currencySymbol="$" portfolio={PORTFOLIO} libraries={null} run={FAILED} submitting={false} onRun={() => {}} />,
    <MapSection {...props} run={FAILED} />,
    <ToastProvider><FinanceSection {...props} run={FAILED} /></ToastProvider>,
  ]) {
    const { container, unmount } = await mount(section);
    expect(container.textContent).toContain(REASON);
    await unmount();
  }
});

test('the map names the perils it leaves out', async () => {
  const { container } = await mount(<MapSection {...props} run={PARTIAL} />);
  expect(container.textContent).toContain('Not modelled, so not on this map: hail');
});
