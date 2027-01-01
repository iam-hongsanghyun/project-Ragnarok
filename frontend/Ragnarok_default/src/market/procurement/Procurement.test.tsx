/** The pages of procurement: what each field group shows, what is sent, and the result card. One offer, one tariff, no solve. */
import React from 'react';
import { afterEach, beforeEach, describe, expect, it } from '@jest/globals';
import type { ProcurementPlanResult, WorkbookModel } from 'app/types';
import { button, click, mount, setValue, stubFetch, type Mounted } from 'app/testing/dom';
import { takenText } from './cards/ProcurementCard';
import { cellsOf, daysText, demandFields, monthsText, numbersIn, offerFields, setDemand, setOffer, standingOn } from './logic/tables';
import { EquipmentSection } from './sections/Equipment';
import { OffersSection } from './sections/Offers';
import { ResultSection } from './sections/Result';
import { newSiteOf, SiteSection } from './sections/Site';
import { ByHour, TariffsSection } from './sections/Tariffs';

const EMPTY = { sites: [], offers: [], tariffs: [], series: [], tariffByHour: {}, problems: [], enabled: false };
const model = (sheets: Record<string, object[]>) => sheets as unknown as WorkbookModel;
let mounted: Mounted | null = null;
beforeEach(() => { localStorage.clear(); });
afterEach(async () => { await mounted?.unmount(); mounted = null; });
const field = (label: string) => mounted!.container.querySelector<HTMLInputElement>(`[aria-label="${label}"]`);
const keys = (fields: { key: string }[]) => fields.map((f) => f.key);

describe('the fields of an offer', () => {
  it('shows only the prices of the structure, and only what the kind can have', () => {
    expect(keys(offerFields({ kind: 'delivered', structure: 'index' }).price)).toEqual(['margin', 'delivery_charge', 'fixed_cost']);
    expect(keys(offerFields({ kind: 'settled', structure: 'collar' }).price)).toEqual(['price', 'cap_price', 'premium', 'fixed_cost']);
    expect(keys(offerFields({ kind: 'settled', signed: 'yes' }).volume)).toEqual(['max_mw', 'profile']);
    expect(keys(offerFields({}).price)).toEqual(['delivery_charge', 'fixed_cost']);
  });

  it('clears the cells that a new structure or kind does not use', () => {
    expect(setOffer({ offer: 'A', structure: 'fixed', price: '50' }, 'structure', 'index')).toEqual({ offer: 'A', structure: 'index' });
    expect(setOffer({ offer: 'A', structure: 'floor', price: '50', premium: '2' }, 'structure', 'collar')).toEqual({ offer: 'A', structure: 'collar', price: '50', premium: '2' });
    expect(setOffer({ offer: 'A', take_share: '0.8' }, 'kind', 'settled')).toEqual({ offer: 'A', kind: 'settled' });
  });

  it('sends numbers as numbers, leaves blank cells out and keeps a wrong text for the server to name', () => {
    expect(cellsOf([{ offer: '12', max_mw: '5', price: 'x', seller: ' ', hours: '9' }])).toEqual([{ offer: '12', max_mw: 5, price: 'x', hours: '9' }]);
  });
});

describe('the pages', () => {
  it('Offers: adds one, and saves the table between a push and a reload of the model', async () => {
    const calls = stubFetch(() => ({ json: EMPTY }));
    const order: string[] = [];
    mounted = await mount(<OffersSection model={model({})} onSessionSync={async () => { order.push('sync'); }} onSessionReload={async () => { order.push('reload'); }} />);
    await click(button(mounted.container, 'Add offer'));
    await setValue(field('Kind'), 'delivered');
    await setValue(field('Structure'), 'fixed');
    await setValue(field('Price (currency/MWh)'), '45');
    await setValue(field('Most power (MW)'), '3');
    await click(button(mounted.container, 'Save'));
    const sent = calls.find((c) => c.url.endsWith('/rows'))!.body;
    expect(sent).toMatchObject({ table: 'offers', replace: true, rows: [{ offer: 'Offer', kind: 'delivered', structure: 'fixed', price: 45, max_mw: 3 }] });
    expect(order).toEqual(['sync', 'reload']);
  });

  it('Offers: keeps the draft and shows the reason of a refusal', async () => {
    stubFetch((url) => (url.endsWith('/rows') ? { status: 400, json: { detail: 'max_mw is below 0' } } : { json: EMPTY }));
    mounted = await mount(<OffersSection model={model({ RAGNAROK_BuyOffers: [{ offer: 'A', max_mw: 5 }] })} />);
    await setValue(field('Most power (MW)'), '-5');
    await click(button(mounted.container, 'Save'));
    expect(mounted.container.querySelector('[role="alert"]')?.textContent).toBe('max_mw is below 0');
    expect(field('Most power (MW)')!.value).toBe('-5');
  });

  it('Tariffs: shows the sum by hour, an hour without a price and one with two lines', async () => {
    const hours = Array.from({ length: 24 }, (_, h) => (h === 0 ? null : 50));
    mounted = await mount(<ByHour days={[{ months: [1, 2, 3, 11], days: [0, 1, 2, 3, 4], hours, lines: hours.map((_, h) => (h === 0 ? 0 : h === 9 ? 2 : 1)) }]} />);
    const cells = Array.from(mounted.container.querySelectorAll('tbody td')).map((c) => c.textContent);
    expect([cells[0], cells[1], cells[2], cells[3], cells[11]]).toEqual(['Jan-Mar, Nov', 'Mon-Fri', 'none', '50', '50 (2)']);
    expect(mounted.container.querySelector('[role="alert"]')?.textContent).toContain('No line holds');
    expect([monthsText([1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12]), daysText([6])]).toEqual(['all', 'Sun']);
  });

  it('Tariffs: a renamed tariff keeps its lines together', async () => {
    const calls = stubFetch(() => ({ json: EMPTY }));
    mounted = await mount(<TariffsSection model={model({ RAGNAROK_BuyTariffs: [{ tariff: 'T', part: 'energy', price: 70 }, { tariff: 'T', part: 'fixed', price: 500 }] })} />);
    await setValue(field('Name'), 'Retail');
    expect(field('Price (currency/month), fixed line 1')!.value).toBe('500');
    await click(button(mounted.container, 'Save'));
    expect(calls.find((c) => c.url.endsWith('/rows'))!.body.rows).toEqual([{ tariff: 'Retail', part: 'energy', price: 70 }, { tariff: 'Retail', part: 'fixed', price: 500 }]);
  });

  it('Tariffs: a demand line shows what its basis needs, tiers and levies are lines, and a group goes to every line', async () => {
    expect(keys(demandFields({ demand_basis: 'month' }))).toEqual(['line', 'demand_basis', 'price', 'months', 'days', 'hours']);
    expect(setDemand({ demand_basis: 'last_months', floor_share: '0.8', price: '9' }, 'demand_basis', 'contracted')).toEqual({ demand_basis: 'contracted', price: '9' });
    const calls = stubFetch(() => ({ json: EMPTY }));
    mounted = await mount(<TariffsSection model={model({ RAGNAROK_BuyTariffs: [{ tariff: 'T', part: 'energy', price: 70 }] })} />);
    expect(field('From (MWh/month), energy line 1')).toBeNull();
    await click(button(mounted.container, 'Use tiers by monthly quantity'));
    await setValue(field('To (MWh/month), energy line 1'), '500');
    await setValue(field('Group to choose one from'), 'supply');
    await click(button(mounted.container, 'Add demand line'));
    await setValue(field('Power that is paid'), 'last_months');
    await setValue(field('Months before that count'), '2');
    await setValue(field('Highest power of the months before the run (MW)'), '12, 5');
    await click(button(mounted.container, 'Add levy line'));
    await setValue(field('Share (0.1 = 10 %), levy line 1'), '0.1');
    await click(button(mounted.container, 'Save'));
    expect(calls.find((c) => c.url.endsWith('/rows'))!.body.rows).toEqual([
      { tariff: 'T', part: 'energy', price: 70, to_mwh: 500, choose_one: 'supply' },
      { tariff: 'T', part: 'demand', choose_one: 'supply', demand_basis: 'last_months', look_back_months: 2, earlier_peaks: '12, 5' },
      { tariff: 'T', part: 'levy', choose_one: 'supply', price: 0.1 },
    ]);
  });

  it('Site: switches what a run solves, and makes a site from the form', async () => {
    const calls = stubFetch(() => ({ json: EMPTY }));
    const set: unknown[] = [];
    mounted = await mount(<SiteSection model={model({})} procurementConfig={{ enabled: false }} onProcurementConfigChange={(c) => set.push(c)} />);
    await click(button(mounted.container, 'The site'));
    expect(set).toEqual([{ enabled: true }]);
    await setValue(field('Load (MW)'), '8');
    await click(button(mounted.container, 'Make the site'));
    expect(calls.find((c) => c.url.endsWith('/site'))!.body).toMatchObject({ site: 'Site', load_mw: 8 });
  });

  it('Site: names what the form still needs', () => {
    expect(() => newSiteOf('flat', { site: 'S' })).toThrow('Load (MW) is needed');
    expect(() => newSiteOf('hours', { site: 'S', values: '1, 2 x' })).toThrow('"x" is not a number');
    expect(newSiteOf('model', { site: 'S', buses: 'a, b' })).toEqual({ site: 'S', buses: 'a, b' });
    expect(numbersIn('1, 2\n3')).toEqual([1, 2, 3]);
  });

  it('DER: lists what stands at the site and opens the builders on its bus', async () => {
    const sheets = {
      RAGNAROK_BuySites: [{ site: 'Plant', buses: 'm' }], buses: [{ name: 'm' }, { name: 'far' }, { name: 'cell', carrier: 'battery' }],
      generators: [{ name: 'PV', bus: 'm', carrier: 'solar', p_nom_extendable: true, p_nom_max: 4 }, { name: 'other', bus: 'far', p_nom: 9 }],
      links: [{ name: 'charge', bus0: 'm', bus1: 'cell', p_nom: 1 }, { name: 'line', bus0: 'm', bus1: 'far', p_nom: 7 }], stores: [{ name: 'B', bus: 'cell', e_nom: 2 }],
    };
    expect(standingOn(sheets, ['m']).map((r) => [r.name, r.size])).toEqual([['PV', 'chosen by the run, at most 4 MW'], ['B', '2 MWh'], ['charge', '1 MW'], ['line', '7 MW']]);
    const opened: string[][] = [];
    mounted = await mount(<EquipmentSection model={model(sheets)} onNavigate={() => undefined} onAddOnBus={(s, b) => opened.push([s, b])} onBuildOnBus={(t, b) => opened.push([t, b])} />);
    await click(button(mounted.container, 'Solar or another generator'));
    await click(button(mounted.container, 'Battery'));
    expect(opened).toEqual([['generators', 'm'], ['storage/plants/composites', 'm']]);
  });

  it('Result: the plan, the bill and the price at which an offer would be taken', async () => {
    const offer = {
      offer: 'B', seller: '', kind: 'delivered', structure: 'fixed', signed: false, renewable: false, mw: 0, maxMw: 5, energyMwh: 0, resoldMwh: 0, unusedMwh: 0, settlement: 0, cost: 0,
      takenAt: 62.5, takenAtColumn: 'price', takenAtReason: null,
    };
    const data: ProcurementPlanResult = {
      definition: 'Units.', total: 1200, hours: 24, years: 1, notes: ['No demand charge is entered.'],
      sites: [{
        site: 'Plant', meter: 'm', demandMwh: 24, boughtMwh: 24, renewableMwh: 0, unservedMwh: 0, offers: [offer], billTotal: 1200, equipment: [], equipmentTotal: 0, total: 1200, averageCost: 50, notes: [],
        bill: [{ source: 'tariff', name: 'T', line: 'energy 1', quantity: 24, unit: 'MWh', cost: 1200, note: 'tier from 0 MWh a month' }], tariff: 'T',
        demand: [{ line: 'peak', basis: 'last_months', month: '2030-01', share: 0.5, peakMw: 4, peakAt: '2030-01-01 09:00:00', billedMw: 8, because: '0.8 of 10 MW in 2029-12', cost: 4000 }],
        tariffs: [
          { tariff: 'T', chosen: true, bill: [], billTotal: 1200, total: 1200, more: 0, reason: '' },
          { tariff: 'U', chosen: false, bill: [{ source: 'tariff', name: 'U', line: 'flat', quantity: 24, unit: 'MWh', cost: 1300, note: '' }], billTotal: 1300, total: 1350, more: 150, reason: '' },
        ],
      }],
    };
    mounted = await mount(<ResultSection procurementResult={data} procurementConfig={{ enabled: true }} currencySymbol="$" onNavigate={() => undefined} />);
    expect(mounted.container.querySelector('[data-table="bill"]')?.textContent).toContain('energy 1 (tier from 0 MWh a month)24 MWh');
    expect(mounted.container.textContent).toContain('No demand charge is entered');
    expect(mounted.container.querySelector('[data-table="demand"] tbody')?.textContent).toBe('2030-01peak42030-01-01 09:00:0080.8 of 10 MW in 2029-120.54,000');
    expect(mounted.container.querySelector('[data-table="tariffs"] tbody')?.textContent).toBe('Tchosen1,2001,200-U1,3001,350150');
    expect(mounted.container.querySelector('details')?.textContent).toContain('Bill under U');
    expect(takenText(offer)).toBe('Not taken. It would be at a price of 62.5 per MWh.');
    expect(takenText({ ...offer, takenAt: null, takenAtReason: 'It is taken.' })).toBe('It is taken.');
  });
});
