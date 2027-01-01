/** The pages of procurement: what each field group shows, what is sent, and the result card. One offer, one tariff, no solve. */
import React from 'react';
import { afterEach, beforeEach, describe, expect, it } from '@jest/globals';
import type { PathwayConfig, ProcurementPlanResult, WorkbookModel } from 'app/types';
import { button, click, mount, setValue, stubFetch, type Mounted } from 'app/testing/dom';
import { takenText } from './cards/ProcurementCard';
import { cellsOf, daysText, demandFields, monthsText, numbersIn, offerFields, offerYearFields, programFields, setDemand, setOffer, setProgram, setTarget, showsYears, standingOn, targetFields } from './logic/tables';
import { EquipmentSection } from './sections/Equipment';
import { OffersSection } from './sections/Offers';
import { newHeatOf } from './sections/Heat';
import { ProgramsSection } from './sections/Programs';
import { ResultSection } from './sections/Result';
import { newSiteOf, SiteSection } from './sections/Site';
import { TargetSection } from './sections/Target';
import { ByHour, TariffsSection } from './sections/Tariffs';

const EMPTY = { sites: [], offers: [], tariffs: [], targets: [], programs: [], series: [], tariffByHour: {}, problems: [], enabled: false };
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
    expect(keys(demandFields({ demand_basis: 'month' }))).toEqual(['line', 'demand_basis', 'demand_of', 'price', 'months', 'days', 'hours']);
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
    mounted = await mount(<EquipmentSection model={model(sheets)} onNavigate={() => undefined} onAddOnBus={(s, b) => opened.push([s, b])} onBuildOnBus={(t, b) => opened.push([t, b])} onApplyConversion={() => undefined} discountRate={null} />);
    await click(button(mounted.container, 'Solar or another generator'));
    await click(button(mounted.container, 'Battery'));
    expect(opened).toEqual([['generators', 'm'], ['storage/plants/composites', 'm']]);
  });

  it('DER: shows boiler and heat demand, and offers what makes heat on the buses of the site', async () => {
    const sheets = {
      RAGNAROK_BuySites: [{ site: 'Plant', buses: 'm', gas_bus: 'g' }], buses: [{ name: 'm' }, { name: 'g', carrier: 'gas' }, { name: 'Plant heat', carrier: 'heat' }],
      loads: [{ name: 'warm', bus: 'Plant heat', p_set: 9 }], links: [{ name: 'boiler', bus0: 'g', bus1: 'Plant heat', p_nom: 10 }],
    };
    const end = { role: 'carrier', carrier: 'heat' };
    const items = [{ id: 'ccgt', label: 'CCGT', input: { role: 'carrier', carrier: 'gas', fuel: true }, output: { role: 'power' } }, { id: 'heat_pump', label: 'Heat pump', input: { role: 'power' }, output: end },
      { id: 'chp', label: 'CHP', input: { role: 'carrier', carrier: 'gas', fuel: true }, output: { role: 'power' }, output2: end }].map((t) => ({ description: '', capacityBasis: 'input', ...t }));
    const calls = stubFetch((url) => ({ json: url.endsWith('/conversions') ? { items } : { fragment: { sheets: { links: [{}] } }, anchorBus: 'm' } }));
    const added: unknown[] = [];
    mounted = await mount(<EquipmentSection model={model(sheets)} onNavigate={() => undefined} onAddOnBus={() => undefined} onBuildOnBus={() => undefined} onApplyConversion={(f) => added.push(f)} discountRate={0.05} />);
    expect(mounted.container.querySelector('[data-table="procurement-equipment"] tbody')?.textContent).toContain('boilerlinksg, Plant heat10 MW');
    await click(button(mounted.container, 'Heat pump, electric boiler or CHP'));
    const technology = mounted.container.querySelector<HTMLSelectElement>('.conversion-picker select')!;
    expect(Array.from(technology.options).map((o) => o.value)).toEqual(['heat_pump', 'chp']);
    await click(button(mounted.container, 'Add Heat pump'));
    expect(calls.filter((c) => c.url.endsWith('/conversion')).pop()!.body.carrierBuses).toEqual({ heat: 'Plant heat' });
    await setValue(technology as never, 'chp');
    await click(button(mounted.container, 'Add CHP'));
    expect(calls.filter((c) => c.url.endsWith('/conversion')).pop()!.body).toMatchObject({ templateId: 'chp', anchorBus: 'm', carrierBuses: { heat: 'Plant heat', gas: 'g' }, fuelSupply: false });
    expect(added).toHaveLength(2);
  });

  it('a certificate shows its own fields, and a changed kind clears what the new one does not use', () => {
    const fields = offerFields({ kind: 'certificate' });
    expect([keys(fields.basics), keys(fields.price), keys(fields.volume)]).toEqual([['kind', 'seller', 'signed', 'active'], ['price'], ['max_mwh']]);
    expect(setOffer({ offer: 'A', structure: 'fixed', price: '5', max_mw: '3', renewable: 'yes' }, 'kind', 'certificate')).toEqual({ offer: 'A', kind: 'certificate', price: '5' });
    expect(keys(offerFields({ energy: 'gas' }).basics)).not.toContain('renewable');
  });

  it('Target: what counts follows the matching, and a generator is called renewable by its row', async () => {
    expect(targetFields({ matching: 'hour' }).find((f) => f.key === 'counts')!.options!.map(([v]) => v)).toEqual(['offers', 'own']);
    expect(setTarget({ counts: 'own, certificates' }, 'matching', 'hour')).toEqual({ matching: 'hour', counts: 'own' });
    const calls = stubFetch(() => ({ json: EMPTY }));
    const written: unknown[][] = [];
    const sheets = { RAGNAROK_BuySites: [{ site: 'Plant', buses: 'm' }], generators: [{ name: 'far', bus: 'x' }, { name: 'PV', bus: 'm', carrier: 'solar' }], carriers: [{ name: 'solar', renewable: true }] };
    mounted = await mount(<TargetSection model={model(sheets)} onUpdateRow={(...a) => written.push(a)} />);
    await click(button(mounted.container, 'Add target'));
    await setValue(field('Renewable share of all power the site uses (0 to 1)'), '0.5');
    await setValue(field('Matched'), 'month');
    await click(button(mounted.container, 'Own renewable equipment'));
    await click(button(mounted.container, 'Certificates'));
    await click(button(mounted.container, 'Save'));
    expect(calls.find((c) => c.url.endsWith('/rows'))!.body).toMatchObject({ table: 'targets', rows: [{ target: 'Target', share: 0.5, matching: 'month', counts: 'own, certificates' }] });
    expect(field('Renewable, PV')!.textContent).toContain('As its carrier (renewable)');
    await setValue(field('Renewable, PV'), 'no');
    expect(written).toEqual([['generators', 1, 'renewable', 'no']]);
  });

  it('Programs: the unit of the payment is asked with the payment, and the table is saved', async () => {
    expect(keys(programFields({}).payment)).toEqual(['available_price', 'delivered_price', 'penalty']);
    expect(setProgram({ available_price: '9', available_per: 'year' }, 'available_price', '')).toEqual({ available_price: '' });
    const calls = stubFetch(() => ({ json: EMPTY }));
    mounted = await mount(<ProgramsSection model={model({})} />);
    await click(button(mounted.container, 'Add program'));
    await setValue(field('Payment for power kept ready (currency/MW)'), '20');
    await setValue(field('Paid for each'), 'hour');
    await setValue(field('Longest call (hours)'), '2');
    await click(button(mounted.container, 'Save'));
    expect(calls.find((c) => c.url.endsWith('/rows'))!.body).toMatchObject({ table: 'programs', rows: [{ program: 'Program', available_price: 20, available_per: 'hour', call_hours: 2 }] });
  });

  it('Site: a site without heat shows no open point, and its heat is added on request', async () => {
    const calls = stubFetch(() => ({ json: EMPTY }));
    mounted = await mount(<SiteSection model={model({ RAGNAROK_BuySites: [{ site: 'Plant', buses: 'm' }], buses: [{ name: 'm' }] })} procurementConfig={{ enabled: true }} onProcurementConfigChange={() => undefined} />);
    expect(mounted.container.querySelector('.section-tab-mark')).toBeNull();
    await click(button(mounted.container, 'Add heat to the site'));
    await setValue(field('Heat (MW)'), '9');
    await click(button(mounted.container, 'Add the heat'));
    expect(calls.find((c) => c.url.endsWith('/heat'))!.body).toMatchObject({ site: 'Plant', use: 'heat', mw: 9 });
  });

  it('Heat: the form gives the request, and names what is missing', () => {
    expect(newHeatOf('S', 'gas', 'flat', { mw: '10', boiler_efficiency: '0.9' })).toEqual({ site: 'S', use: 'gas', mw: 10, boiler_efficiency: 0.9 });
    expect(newHeatOf('S', 'heat', 'yearly', { yearly_mwh: '100', shape: 'day' })).toEqual({ site: 'S', use: 'heat', yearly_mwh: 100, shape: 'day' });
    expect(() => newHeatOf('S', 'gas', 'flat', { mw: '10' })).toThrow('Efficiency of the boiler');
  });

  it('Years: a sub-tab of Offers and Tariffs that a project with one year does not show', async () => {
    const calls = stubFetch(() => ({ json: EMPTY }));
    const several = { enabled: true, planningMode: 'pathway', snapshotMappingMode: 'repeat_all_snapshots', selectedPeriod: null, periods: [2030, 2035].map((period) => ({ period, objectiveWeight: 5, yearsWeight: 5 })) } as unknown as PathwayConfig;
    const sheets = { RAGNAROK_BuyOffers: [{ offer: 'A', kind: 'delivered', structure: 'fixed', price: 40, max_mw: 5 }], RAGNAROK_BuyTariffs: [{ tariff: 'T', part: 'energy', price: 50 }, { tariff: 'T', part: 'fixed', price: 9 }] };
    expect([showsYears({ ...several, enabled: false }, [{ offer: 'A' }]), showsYears(undefined, [{ offer: 'A', term_years: '5' }]), showsYears(several, [])]).toEqual([false, true, true]);
    expect(keys(offerYearFields({ signed: 'yes', indexation: '0.02' }))).toEqual(['start_from', 'term_years', 'indexation', 'price_year']);
    expect(setOffer({ offer: 'A', start_to: '2035' }, 'signed', 'yes')).toEqual({ offer: 'A', signed: 'yes' });
    expect(keys(targetFields({}, true))).toContain('year');
    mounted = await mount(<OffersSection model={model(sheets)} />);
    expect(field('Term (years)')).toBeNull();
    await mounted.unmount();
    mounted = await mount(<OffersSection model={model(sheets)} pathwayConfig={several} />);
    expect(mounted.container.textContent).toContain('The run models the years 2030, 2035');
    await setValue(field('Last year in which it can begin'), '2035');
    await setValue(field('Term (years)'), '10');
    await click(button(mounted.container, 'Save'));
    expect(calls.find((c) => c.url.endsWith('/rows'))!.body.rows).toEqual([{ offer: 'A', kind: 'delivered', structure: 'fixed', price: 40, max_mw: 5, start_to: 2035, term_years: 10 }]);
    await mounted.unmount();
    mounted = await mount(<TariffsSection model={model(sheets)} pathwayConfig={several} />);
    await setValue(field('To year, energy 1'), '2034');
    await setValue(field('Change each year (0.02 = 2 %), fixed 1'), '0.02');
    await click(button(mounted.container, 'Save'));
    expect(calls.filter((c) => c.url.endsWith('/rows')).pop()!.body.rows).toEqual([{ tariff: 'T', part: 'energy', price: 50, to_year: 2034 }, { tariff: 'T', part: 'fixed', price: 9, change: 0.02 }]);
    await mounted.unmount();
    mounted = await mount(<ByHour days={[{ months: [1], days: [0], hours: Array(24).fill(5), lines: Array(24).fill(1), years: [2030, null] }]} />);
    expect(mounted.container.querySelector('tbody td')?.textContent).toBe('from 2030');
  });

  it('Result of several years: what holds in each, and the total as present value and undiscounted', async () => {
    const offer = (mw: number, cost: number) => ({
      offer: 'A', seller: '', kind: 'delivered', structure: 'fixed', signed: false, renewable: false, mw, maxMw: 5, energyMwh: 0, resoldMwh: 0, unusedMwh: 0, settlement: 0, cost,
      takenAt: null, takenAtColumn: 'price', takenAtReason: 'It is taken.', start: 2030, end: 2034, countedFrom: 2030, countedTo: 2034, inForce: mw > 0,
    });
    const line = (name: string, cost: number) => ({ source: name === 'A' ? 'offer' : 'tariff', name, line: 'energy', quantity: 1, unit: 'MWh', cost });
    const battery = (size: number) => ({ component: 'StorageUnit', name: 'B', carrier: 'battery', chosen: true, size, unit: 'MW', fixedCost: 0, runningCost: 0, cost: 0, energyMwh: 0, standsFrom: 2035, standsTo: 2039 });
    const year = (of: number, mw: number, name: string, cost: number, size: number) => ({
      year: of, to: of + 4, weight: 4, stands: 5, offers: [offer(mw, cost)], bill: [line(name, cost)], billTotal: cost, equipment: [battery(size)], equipmentTotal: 0, total: cost, targets: [],
    });
    const data: ProcurementPlanResult = {
      definition: '', total: 1200, undiscounted: 1500, hours: 2, years: 1, notes: [],
      sites: [{
        site: 'Plant', meter: 'm', demandMwh: 2, boughtMwh: 2, renewableMwh: 0, unservedMwh: 0, offers: [offer(5, 400)], bill: [line('A', 400), line('T', 800)], billTotal: 1200, tariff: 'T', tariffs: [], demand: [],
        equipment: [battery(2)], equipmentTotal: 0, total: 1200, undiscounted: 1500, averageCost: null, notes: [], years: [year(2030, 5, 'A', 100, 0), year(2035, 0, 'T', 200, 2)],
      }],
    };
    mounted = await mount(<ResultSection procurementResult={data} procurementConfig={{ enabled: true }} currencySymbol="$" onNavigate={() => undefined} />);
    const text = (table: string) => Array.from(mounted!.container.querySelectorAll(`[data-table="${table}"] tr`)).map((r) => Array.from(r.children).map((c) => c.textContent).join('|'));
    expect(text('years')).toEqual([
      'Costs of one year, not discounted ($)|2030-2034|2035-2039', 'Contracts in force', 'A|5 MW|-', 'Own equipment that stands', 'B|-|2 MW', 'Costs', 'A, energy|100|-', 'T, energy|-|200', 'Bill|100|200', 'Own equipment|0|0',
      'Total of the year|100|200', 'Counts in the present value with|4|4',
    ]);
    expect(text('total')).toEqual(expect.arrayContaining(['Total, present value|1,200 $', 'Total of all years, not discounted|1,500 $']));
    expect(text('plan')[1]).toContain('fixed|2030-2034|5 of 5');
    expect(text('equipment')[1]).toContain('2035-2039');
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
    const figures = (gasMwh: number, total: number) => ({ powerMwh: 24, gasMwh, powerBill: 1200, gasBill: 9 * gasMwh, equipment: 0, total, tonnes: null });
    Object.assign(data.sites[0], {
      gasMwh: 5, bills: { power: 1200, gas: 45 }, emissions: { tonnes: null, missing: ['gas'] }, compared: { today: figures(10, 1290), plan: figures(5, 1245), change: figures(-5, -45), reason: '' },
      targets: [{ target: 'Green', share: 0.5, matching: 'year', counts: ['own'], shortfallPrice: 20, usedMwh: 24, dueMwh: 12, renewableMwh: 6, certificatesMwh: 3, shortfallMwh: 3, shortfallCost: 60, reached: 0.375, shareYear: 0.375, shareMonth: 0.375, shareHour: 0.25, months: [], hoursOfDay: [] }],
      programs: [{ program: 'Ready', mw: 2, availablePayment: 48, deliveredMwh: 0, deliveredPayment: 0, missedMwh: 0, penalty: 0, income: 48, calls: 0, callableHours: 24, readyHours: 24, equipment: [{ name: 'B', readyMw: 2, deliveredMwh: 0 }], how: 'No calls are entered.' }],
    });
    mounted = await mount(<ResultSection procurementResult={data} procurementConfig={{ enabled: true }} currencySymbol="$" onNavigate={() => undefined} />);
    expect(mounted.container.querySelector('[data-table="bill"]')?.textContent).toContain('energy 1 (tier from 0 MWh a month)24 MWh');
    expect(mounted.container.textContent).toContain('No demand charge is entered');
    expect(mounted.container.querySelector('[data-table="demand"] tbody')?.textContent).toBe('2030-01peak42030-01-01 09:00:0080.8 of 10 MW in 2029-120.54,000');
    expect(mounted.container.querySelector('[data-table="tariffs"] tbody')?.textContent).toBe('Tchosen1,2001,200-U1,3001,350150');
    expect(Array.from(mounted.container.querySelectorAll('details')).map((d) => d.textContent).join()).toContain('Bill under U');
    expect(mounted.container.querySelector('[data-table="target"]')?.textContent).toContain('Reached37.5 %');
    expect(mounted.container.querySelector('[data-table="programs"] tbody')?.textContent).toBe('Ready248000048B');
    expect(mounted.container.querySelector('[data-table="compared"] tbody')?.textContent).toContain('Gas bought (MWh)105-5');
    expect(mounted.container.textContent).toContain('co2_emissions is not stated for the carrier gas');
    expect(takenText(offer)).toBe('Not taken. It would be at a price of 62.5 per MWh.');
    expect(takenText({ ...offer, takenAt: null, takenAtReason: 'It is taken.' })).toBe('It is taken.');
    expect(takenText({ ...offer, mw: 5, takenAt: null, takenAtReason: 'It is taken.', sameCostUpToMw: 6 })).toBe('It is taken. 5 MW is the least for this plan; up to 6 MW costs the same.');
  });
});
