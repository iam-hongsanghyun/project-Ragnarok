/** Risk, comparison and the old form: what is sent, what is shown, and that nothing of the old form is lost. No solve. */
import React from 'react';
import { afterEach, beforeEach, describe, expect, it } from '@jest/globals';
import type { ProcurementRiskResult, WorkbookModel } from 'app/types';
import { button, click, mount, settle, setValue, stubFetch, type Mounted } from 'app/testing/dom';
import { RiskCard } from './cards/RiskCard';
import { oldForm } from './logic/oldForm';
import { cellsOf, draftOf, offerFields, setOffer, setRisk } from './logic/tables';
import { Comparison } from './sections/Comparison';
import { RiskSection } from './sections/Risk';

const EMPTY = { sites: [], offers: [], tariffs: [], targets: [], programs: [], risk: [], scenarios: [], series: [], tariffByHour: {}, problems: [], enabled: false };
const model = (sheets: Record<string, object[]>) => sheets as unknown as WorkbookModel;
let mounted: Mounted | null = null;
beforeEach(() => { localStorage.clear(); });
afterEach(async () => { await mounted?.unmount(); mounted = null; });
const field = (label: string) => mounted!.container.querySelector<HTMLInputElement>(`[aria-label="${label}"]`);
const rows = (table: string) => Array.from(mounted!.container.querySelectorAll(`[data-table="${table}"] tr`)).map((r) => Array.from(r.children).map((c) => c.textContent).join('|'));
const store = (values: Record<string, unknown>) => Object.entries(values).forEach(([k, v]) => localStorage.setItem(`ui:procurement:${k}`, JSON.stringify(v)));

describe('rows that are left out, and the side of a settled contract', () => {
  it('reads every way to say no, and drops a yes that is the default', () => {
    expect(draftOf([{ offer: 'A', active: false }, { offer: 'B', active: 'yes' }, { offer: 'C', active: 'No' }])).toEqual([{ offer: 'A', active: 'no' }, { offer: 'B' }, { offer: 'C', active: 'no' }]);
    expect(cellsOf([{ offer: 'A', active: 'no' }])).toEqual([{ offer: 'A', active: 'no' }]);
  });
  it('asks for the side of a settled contract only', () => {
    expect(offerFields({ kind: 'settled' }).basics.map((f) => f.key)).toContain('side');
    expect(offerFields({ kind: 'delivered' }).basics.map((f) => f.key)).not.toContain('side');
    expect(setOffer({ kind: 'settled', side: 'sell' }, 'kind', 'delivered')).toEqual({ kind: 'delivered' });
  });
});

describe('the page Risk', () => {
  it('asks for the numbers of a draw only with one, and saves both tables with one button', async () => {
    const calls = stubFetch(() => ({ json: EMPTY }));
    mounted = await mount(<RiskSection model={model({})} />);
    await click(button(mounted.container, 'Look at risk'));
    expect(field('Start of the random numbers')).toBeNull();
    await setValue(field('Level of the CVaR (0 to below 1)'), '0.9');
    await setValue(field('Weight of risk (0 to 1), one or several'), '0, 1');
    await setValue(field('Scenarios to draw'), '3');
    await setValue(field('Start of the random numbers'), '5');
    await click(button(mounted.container, 'Add scenario'));
    const saves = Array.from(mounted.container.querySelectorAll('button')).filter((b) => b.textContent === 'Save');
    expect(saves).toHaveLength(1);
    await click(saves[0]);
    expect(calls.find((c) => c.url.endsWith('/rows'))!.body).toMatchObject({ table: 'risk', replace: true, rows: [{ risk: 'Risk', cvar_level: 0.9, risk_weight: '0, 1', scenarios: 3, seed: 5 }] });
    expect(calls.filter((c) => c.url.endsWith('/rows')).map((c) => (c.body as { table: string }).table)).toEqual(['risk', 'scenarios']);
    expect(setRisk({ risk: 'R', scenarios: '3', seed: '5' }, 'scenarios', '')).toEqual({ risk: 'R', scenarios: '' });
  });
});

describe('results', () => {
  it('shows the plan, a mix by weight, one that cannot be had with its reason, and the scenarios by cost', async () => {
    const mix = { offers: [{ offer: 'Fixed', mw: 4, energyMwh: 9 }, { offer: 'Index', mw: 0 }], expected: 120, cvar: 130, best: 110, worst: 130, planned: 121, reason: '' };
    const risk: ProcurementRiskResult = {
      name: 'R', cvarLevel: 0.5, drawn: 0, stated: ['a', 'b'], seed: null, blockHours: null, draws: null, plan: { ...mix, offers: [{ offer: 'Index', mw: 4 }], expected: 100, cvar: 150 },
      mixes: [{ ...mix, weight: 1, most: null }, { weight: null, most: 90, offers: [], expected: null, cvar: null, best: null, worst: null, planned: null, reason: 'No mix has a CVaR of 90 or less.' }],
      scenarios: [{ scenario: 'dear', cost: 150 }, { scenario: 'cheap', cost: 50 }], offers: [{ offer: 'Index', planned: 90, expected: 100, cvar: 150, best: 50, worst: 150 }], notes: ['A battery does not react.'],
    };
    mounted = await mount(<RiskCard risk={risk} currencySymbol="$" />);
    expect(rows('risk-mixes').slice(1)).toEqual(['The plan|Index 4 MW|100|150|110|130', 'Weight of risk 1|Fixed 4 MW (9 MWh)|120|130|110|130', 'CVaR at most 90|No mix has a CVaR of 90 or less.|-|-|-|-']);
    expect(rows('risk-scenarios').slice(1)).toEqual(['cheap|50', 'dear|150']);
    expect(mounted.container.textContent).toContain('the mean cost of the dearest 50 %');
  });

  it('compares the chosen runs with the first, and shows the reason of a refusal', async () => {
    let refuse = false;
    const calls = stubFetch((url) => (url.endsWith('/api/runs') ? { json: { runs: [{ name: 'r1', label: 'Today' }, { name: 'r2', label: 'No PPA' }] } }
      : refuse ? { status: 422, json: { detail: 'No site was solved in No PPA.' } } : { json: {
        cases: [{ run: 'r1', label: 'Today' }, { run: 'r2', label: 'No PPA' }], currency: 'EUR', notes: ['n'],
        rows: [{ part: 'total', site: 'S', year: null, item: 'Total cost', unit: 'currency', values: [100, 130], change: [0, 30] }, { part: 'target', site: 'S', year: 2030, item: 'Green', unit: 'share', values: [0.5, null], change: [0, null] }],
      } }));
    mounted = await mount(<Comparison />);
    await settle();
    const pick = () => field('Add a case');
    await setValue(pick(), 'r1');
    expect(mounted.container.textContent).toContain('Choose two or more runs');
    await setValue(pick(), 'r2');
    expect(calls.pop()!.url).toContain('/api/procurement/compare?runs=r1,r2');
    expect(rows('comparison')).toEqual(['Figure|Unit|Today|No PPA|No PPA, change', 'Cost', 'Total cost|EUR|100|130|30', 'Renewable share reached', 'Green, 2030||50 %|-|-']);
    refuse = true;
    await click(button(mounted.container, /^Today/));
    await setValue(pick(), 'r1');
    expect(mounted.container.querySelector('[role="alert"]')?.textContent).toBe('No site was solved in No PPA.');
  });
});

describe('the old form', () => {
  const HELD = {
    'own-prices': '20, 100', 'load-mw': 10, 'growth-pct': 5, alpha: 0.9, 'budget-frac': 0.5, bootstrap: 50, seed: 3, stress2x: true, 'stress-multiplier': 2, 'stress-adder': null,
    inst: { ppa: { enabled: true, strike: 45, maxMw: 6 }, forward: { enabled: false, price: 57, maxMw: 2 }, retail: { enabled: true, price: 70 } },
    others: [{ name: 'Lid', kind: 'cap', strike: 90, premium: 3, minMw: -2, maxMw: 4, fromHour: 22, toHour: 6 }, { name: 'Ground', kind: 'floor', strike: 30, premium: 2, minMw: null, maxMw: 5, fromHour: null, toHour: null }],
  };

  it('gives every contract as a row: what was off stays off, sold is sold, and a floor is turned to its side', () => {
    expect(oldForm()).toBeNull();
    store({ inst: { ppa: { enabled: false, strike: null, maxMw: null } }, alpha: 0.95, others: [], 'load-mw': null, 'own-prices': '' });
    expect(oldForm()).toBeNull(); // opened, and nothing entered
    store(HELD);
    const found = oldForm({ offers: ['PPA'] })!;
    const night = Array.from({ length: 24 }, (_, h) => (h >= 22 || h < 6 ? 1 : 0)).join(', ');
    expect(found.rows.offers).toEqual([
      { offer: 'PPA 2', kind: 'settled', structure: 'fixed', price: 45, max_mw: 6 },
      { offer: 'Forward', kind: 'settled', structure: 'fixed', price: 57, max_mw: 2, active: 'no' },
      { offer: 'Lid', kind: 'settled', structure: 'cap', cap_price: 90, premium: 3, max_mw: 4, profile: night },
      { offer: 'Lid, sold', kind: 'settled', structure: 'cap', cap_price: 90, premium: 3, side: 'sell', max_mw: 2, profile: night },
      { offer: 'Ground', kind: 'settled', structure: 'floor', price: 30, premium: -2, side: 'sell', max_mw: 5 },
      { offer: 'Market', kind: 'delivered', structure: 'index', max_mw: 10.5 },
    ]);
    expect(found.rows.tariffs).toEqual([{ tariff: 'Retail', part: 'energy', line: 'energy', price: 70 }]);
    expect(found.rows.risk).toEqual([{ risk: 'Risk', cvar_level: 0.9, risk_weight: '0, 1', scenarios: 50, seed: 3, block_hours: 24, draws: 'all' }]);
    expect(found.rows.scenarios).toEqual([{ scenario: 'As planned' }, { scenario: 'Stress', price_factor: 2 }]);
    expect(found.said.join(' ')).toContain('Load to cover: 10 MW, plus 5 %');
    expect(found.said.join(' ')).toContain('50 % between least risk and least cost');
  });

  it('is offered once: added to what is there, and its settings are gone', async () => {
    store(HELD);
    store({ flexibility: { run: 'r1', ppa: true, strike: 40, mw: 3, generator: 'Sun', excessPct: 50, matching: true, unmatchedPrice: 8 } });
    const calls = stubFetch(() => ({ json: EMPTY }));
    const held = model({ RAGNAROK_BuyOffers: [{ offer: 'Mine', price: 1 }], snapshots: [{ snapshot: 'a' }, { snapshot: 'b' }] });
    mounted = await mount(<RiskSection model={held} />);
    await click(button(mounted.container, 'Add to the tables'));
    await settle(); await settle(); await settle();
    const sent = calls.filter((c) => c.url.endsWith('/rows')).map((c) => c.body as { table: string; rows: Record<string, unknown>[] });
    expect(sent.map((s) => s.table).sort()).toEqual(['offers', 'risk', 'scenarios', 'targets', 'tariffs']);
    const offers = sent.find((s) => s.table === 'offers')!.rows;
    expect(offers[0]).toEqual({ offer: 'Mine', price: 1 });
    expect(offers[offers.length - 1]).toEqual({ offer: 'PPA of flexible demand', kind: 'delivered', structure: 'fixed', price: 40, max_mw: 3, signed: 'yes', profile: 'Sun', take_share: 1, excess_share: 0.5, renewable: 'yes' });
    expect(sent.find((s) => s.table === 'targets')!.rows).toEqual([{ target: 'Hourly matching', share: 1, matching: 'hour', shortfall_price: 8 }]);
    expect(calls.find((c) => c.url.endsWith('/series'))!.body).toMatchObject({ name: 'Earlier prices', values: [20, 100] });
    expect(button(mounted.container, 'Add to the tables')).toBeNull();
    expect(localStorage.getItem('ui:procurement:inst')).toBeNull();
    expect(JSON.parse(localStorage.getItem('ui:procurement:flexibility')!)).toEqual({ run: 'r1' });
    expect(oldForm()).toBeNull();
  });
});
