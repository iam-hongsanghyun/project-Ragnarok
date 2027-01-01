/** The Actor market tab: settings as a project key, check, start, follow, stop, continue, and the cards of a run. */
import React, { act } from 'react';
import { afterEach, beforeEach, describe, expect, it, jest } from '@jest/globals';
import { applyMagoCapability, MAGO_DISABLED_TOOLTIP, resetMagoCapability } from 'app/project_settings/logic/magoCapability';
import { button, click, mount, setValue, settle, type Mounted } from 'app/testing/dom';
import { MARKET_SETTINGS_KEY, type MarketRunDetail } from 'app/market_cards/api';
import { cardsOf, marketCards, tabsOf } from 'app/market_cards/cards';
import type { FunctionId } from 'app/shell/tabs/types';
import { MarketSimView } from './MarketSimView';
import { dailyPrices, priceOption } from './PricesCard';

jest.mock('app/charts/echarts/useEChart', () => ({ useEChart: () => ({ current: null }) }));

const CHAIN_STEP = { key: 'stepHours', label: 'Time step of the MT run', value: 3, startingValue: 3, isSet: false, unit: 'h', meaning: '', effect: '', choices: [], min: 0.25, below: null, group: 'mt' };
const NOTE = 'no PASA is connected: adequacy is not checked';
const base: MarketRunDetail = {
  run: 'r1', title: 'two days', created: '2026-12-23T10:00:00', status: 'running', error: null, settings: {}, stages: ['LT', 'PASA', 'MT', 'ST'], steps: 5, done: 3, seconds: 1,
  last: { stage: 'ST', start: '2030-01-01T00:00:00', year: 2030 }, tables: {},
  log: [
    { position: 0, step: 1, stage: 'LT', year: 2030, start: '2030-01-01T00:00:00', end: '', weight: 1, seconds: 0, notes: [NOTE], info: {} },
    { position: 1, step: 2, stage: 'MT', year: 2030, start: '2030-01-01T00:00:00', end: '', weight: 1, seconds: 0, notes: [NOTE], info: {} },
    { position: 2, step: 3, stage: 'ST', year: 2030, start: '2030-01-01T00:00:00', end: '', weight: 1, seconds: 0, notes: [], info: { price: { N: 40, S: 80 }, use_mwh: 9 } },
  ],
};
const kepco = {
  actor: 'Kepco', members: ['Kepco'], received: { tariff: 300 }, paid: { energy: 100 }, net: 200, opening: { cash: 0, debt: 50 }, closing: { cash: 200, debt: 50 }, unexplained: 0,
};
const statements: Record<string, unknown> = {
  run: 'r1', years: [2030], year: 2030, closed: false, note: null, actors: [kepco, { ...kepco, actor: 'KHNP', net: 7, unexplained: 3 }],
  parents: [{ ...kepco, members: ['Kepco', 'KHNP'], net: 207, unexplained: null }],
};

const short = { step: 2, asked: 1, time: '2031-01', item: 'S', value: 210, mwh: 2520, snapshot: '2031-01-01 12:00', limits: 'ns' };

let run: MarketRunDetail;
let calls: { method: string; path: string; query: URLSearchParams; body: Record<string, unknown> | null }[];
let view: Mounted;
let refused: string | null;
let openedFunctions: string[] = [];
let second: MarketRunDetail | null;

const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, statusText: '', json: async () => body }) as Response;

function serve(input: RequestInfo | URL, init?: RequestInit): Promise<Response> {
  const url = new URL(String(input), 'http://x');
  const path = url.pathname.replace('/api/market', '');
  const method = init?.method ?? 'GET';
  calls.push({ method, path, query: url.searchParams, body: init?.body ? JSON.parse(String(init.body)) : null });
  if (path === '/settings') return Promise.resolve(reply({ connected: { dispatch: true, ledger: true, finance: false, pasa: false, 'actors.table': true, 'actors.mago': false }, chainSettings: { LT: [], MT: [CHAIN_STEP] } }));
  if (path === '/check') return Promise.resolve(reply({ ok: false, problems: ['seed: is not set'], notes: ['2 days'], tables: { RAGNAROK_SimActors: 4 }, steps: null, connected: { dispatch: true } }));
  if (path === '/baseline/side-by-side') {
    const one = { policy: '', stages: ['LT', 'ST'], years: { 2030: { system_cost: 10 } }, total: { system_cost: 10 }, capacity_mw: { 2030: { wind: 100 } } };
    return Promise.resolve(reply({
      years: [2030], runs: [{ ...one, run: 'r1', title: 'two days' }, { ...one, run: 'r2', title: 'with cfd', total: { system_cost: 20 }, capacity_mw: { 2030: { wind: 150 } } }],
      projects: [{ year: 2030, project: 'P1', actor: 'A', needed_price: [60, null], expected_price: [50, 55], wacc_after_tax: [0.05, null] }],
      measures: { system_cost: { unit: 'currency', meaning: '' } }, notes: ['not the same sheets'],
    }));
  }
  if (path === '/rules') {
    return Promise.resolve(reply({ groups: [{ group: 'price', title: 'Price' }], names: [{ name: 'price_cap', group: 'price', kind: 'number', unit: 'currency/MWh', about: 'Highest price.' }] }));
  }
  if (path === '/rules/companies') return Promise.resolve(reply({ connected: true, why: null, decisions: [], rules: [], missing: [] }));
  if (path === '/policies') return Promise.resolve(reply({ groups: [], blocks: [], instruments: [], targets: [], contracts: [], actors: [], plants: [], regions: [], region_columns: [], region_hint: null, look: null, sets: [], asks: [], policy: '', year: null, rows: [], projects: [], unreached: [], problems: [] }));
  if (path === '/contracts') return Promise.resolve(reply({ year: null, names: {}, rules: [], problems: [], sheets: [] }));
  if (path === '/tariffs') return Promise.resolve(reply({ year: null, policy: '', names: {}, problems: [], notes: [], sheets: [], formulas: [] }));
  if (path === '/runs/r1/state') return Promise.resolve(reply({ tables: {} }));
  if (path === '/project-finance/formulas') return Promise.resolve(reply({ kinds: {}, seen: {}, formulas: [] }));
  if (path === '/games') return Promise.resolve(reply({ games: [] }));
  if (path === '/runs' && method === 'POST') return Promise.resolve(refused ? reply({ detail: refused }, 422) : reply(run));
  if (path === '/runs') return Promise.resolve(reply({ runs: second ? [run, second] : [run] }));
  if (path === '/runs/r1/statement') return Promise.resolve(reply(statements));
  if (path === '/runs/r1/table') {
    const offset = Number(url.searchParams.get('offset'));
    const table = url.searchParams.get('table') ?? '';
    if (table === 'pasa') return Promise.resolve(reply({ table, columns: [], total: 1, offset, limit: 1, rows: [short] }));
    if (['dispatch', 'prices', 'shortage'].includes(table)) return Promise.resolve(reply({ table, columns: [], total: 0, offset, limit: 1, rows: [] }));
    const rows = [{ step: 3, actor: 'DC', kind: 'use', subject: 'training', quantity: 12.5, reason: 'saving 40', time: null }];
    return Promise.resolve(reply({ table, columns: [], total: 2, offset, limit: 1, rows }));
  }
  return Promise.resolve(reply(run));
}
const last = (path: string) => calls.filter((c) => c.path === path).slice(-1)[0];
const field = (label: string) => view.container.querySelector<HTMLInputElement>(`[aria-label="${label}"]`);
const wait = async () => { for (let i = 0; i < 5; i += 1) await settle(); };
const tabs = () => Array.from(view.container.querySelectorAll('[data-subtab]')).map((b) => b.getAttribute('data-subtab'));
const go = async (tab: string) => { await click(view.container.querySelector(`[data-subtab="${tab}"]`)); await wait(); };
/** The cards of the tab that is shown. */
const cards = () => Array.from(view.container.querySelectorAll<HTMLElement>('[data-tab]')).filter((t) => t.style.display !== 'none')
  .flatMap((t) => marketCards().filter((c) => t.querySelector(`[aria-label="${c.title}"]`)).map((c) => c.id));
/** What the shown tab says about cards in other menus. */
const elsewhere = () => Array.from(view.container.querySelectorAll<HTMLElement>('[data-tab]')).filter((t) => t.style.display !== 'none')
  .map((t) => t.querySelector('[aria-label="In other menus"]')?.textContent ?? '').join(' ');
const stored = () => JSON.parse(window.localStorage.getItem(MARKET_SETTINGS_KEY) ?? 'null');
const show = async (home?: FunctionId) => {
  view = await mount(<MarketSimView home={home} model={{ RAGNAROK_SimPolicies: [{ policy: 'cfd' }, { policy: 'cfd' }, { policy: 'loans' }] }} onEdit={async () => undefined} pollSeconds={2} onOpenChain={() => undefined} onOpenFunction={(id) => { openedFunctions.push(id); }} />);
  for (let i = 0; i < 5; i += 1) await settle();
};

beforeEach(() => {
  window.localStorage.clear();
  run = base;
  calls = [];
  refused = null;
  openedFunctions = [];
  second = null;
  (globalThis as { fetch: unknown }).fetch = jest.fn(serve as never);
});
afterEach(async () => { jest.useRealTimers(); await view?.unmount(); });

describe('settings', () => {
  it('shows the settings of the chain an optimised stage uses, and opens the Chain tab', async () => {
    window.localStorage.setItem(MARKET_SETTINGS_KEY, JSON.stringify({ stages: { LT: 'optimise', MT: 'optimise' } }));
    window.localStorage.setItem('ragnarok:chain:settings', JSON.stringify({ stepHours: 6 }));
    let opened = 0;
    view = await mount(<MarketSimView model={{}} onEdit={async () => undefined} pollSeconds={2} onOpenChain={() => { opened += 1; }} onOpenFunction={() => undefined} />);
    await wait();
    await go('LT');
    expect(view.container.querySelector('[aria-label="Settings of the chain"]')).toBeNull();
    await go('MT');
    const row = view.container.querySelector('[aria-label="Settings of the chain"] tbody tr');
    expect(Array.from(row?.querySelectorAll('td') ?? []).map((c) => c.textContent)).toEqual(['Time step of the MT run', '6', 'h']);
    await click(button(view.container, 'Chain tab'));
    expect(opened).toBe(1);
  });

  it('checks the inputs after an edit of a rule in another menu has reached the session', async () => {
    let arrive = () => {};
    const edits: unknown[] = [];
    const onEdit = (sheet: string, ops: unknown[]) => { edits.push([sheet, ops]); return new Promise<void>((done) => { arrive = done; }); };
    const drawn = (home?: FunctionId) => <MarketSimView key={home ?? 'stages'} home={home} model={{}} onEdit={onEdit} pollSeconds={2} onOpenChain={() => undefined} onOpenFunction={() => undefined} />;
    view = await mount(drawn('market/rules'));
    await wait();
    for (const s of Array.from(view.container.querySelectorAll('summary'))) await click(s);
    await setValue(field('price_cap'), '500');
    await act(async () => { field('price_cap')?.dispatchEvent(new FocusEvent('focusout', { bubbles: true })); });
    await view.rerender(drawn());
    await wait();
    expect(edits).toEqual([['RAGNAROK_SimMarket', [{ op: 'addRow', values: { name: 'price_cap', value: 500, unit: 'currency/MWh' } }]]]);
    await click(button(view.container, 'Check inputs'));
    await wait();
    expect(last('/check')).toBeUndefined();
    await act(async () => { arrive(); });
    await wait();
    expect(last('/check')).toBeTruthy();
  });

  it('starts blank, keeps what is typed in the project, and sends a blank one as null', async () => {
    await show();
    expect(field('First year')?.value).toBe('');
    await setValue(field('First year'), '2030');
    await setValue(field('Seed'), '0');
    await go('ST');
    await setValue(field('Days'), 'periods');
    await click(button(view.container, 'Add period'));
    await setValue(field('Period 1: from'), '01-01');
    await setValue(field('Period 1: weight'), '182.5');
    await go('run');
    await click(field('Policy set: loans'));
    await click(field('Policy set: none'));
    expect(stored()).toEqual({ fromYear: 2030, seed: 0, days: 'periods', periods: [{ from: '01-01', weight: 182.5 }], policy: 'loans' });
    await setValue(field('First year'), '');
    expect(stored().fromYear).toBeUndefined();
    await click(button(view.container, 'Check inputs'));
    expect(last('/check').body?.settings).toEqual({
      stages: null, order: null, ltPlan: null, timing: null, years: null,
      fromYear: null, toYear: null, days: 'periods', periods: [{ from: '01-01', weight: 182.5 }], seriesYear: null, policy: 'loans', policies: null, seed: 0, actors: null,
    });
    expect(view.container.textContent).toContain('seed: is not set');
    await setValue(field('Seed'), '3'); // the check no longer fits
    expect(view.container.textContent).not.toContain('seed: is not set');
  });

  it('gives each stage one of three ways, and asks only for what those that are not off need', async () => {
    window.localStorage.setItem(MARKET_SETTINGS_KEY, JSON.stringify({ days: 'all' }));
    await show();
    for (const s of ['LT', 'PASA', 'MT', 'ST']) expect(field(s)?.value).toBe('simulate');
    await setValue(field('ST'), 'off');
    expect(stored()).toEqual({ days: 'all', stages: { ST: 'off' } });
    await setValue(field('LT'), 'optimise');
    await setValue(field('MT'), 'off');
    // Nobody decides in an optimised LT, and PASA asks nobody.
    expect(field('Decisions from')).toBeNull();
    await click(button(view.container, 'Check inputs'));
    expect(last('/check').body?.settings).toMatchObject({ stages: { LT: 'optimise', MT: 'off', ST: 'off' }, days: 'all' });
    await setValue(field('LT'), 'off');
    expect(field('Decisions from')).toBeNull();
    for (const s of ['LT', 'MT', 'ST']) await setValue(field(s), 'simulate');
    expect(stored()).toEqual({ days: 'all', stages: { LT: 'simulate', MT: 'simulate', ST: 'simulate' } });
  });

  it('keeps the order, the timing and the years of the project, and sends blank values as removed', async () => {
    const kept = { order: 'once', timing: { LT: { every: 5 } }, years: [{ year: 1, standsFor: 5 }] };
    window.localStorage.setItem('ragnarok:market:settings', JSON.stringify(kept));
    await show();
    await setValue(field('Seed'), '3');
    expect(stored()).toEqual({ ...kept, seed: 3 });
    await click(button(view.container, 'Check inputs'));
    const none = { every: null, ahead: null, hours: null };
    expect(last('/check').body?.settings).toMatchObject({ ...kept, timing: { LT: { ...none, every: 5 }, PASA: none, MT: none, ST: none } });
  });

  it('keeps mago visible but disabled and grayed out with tooltip when inactive', async () => {
    resetMagoCapability();
    await show();
    const options = Array.from(field('Decisions from')?.querySelectorAll('option') ?? []);
    expect(options.map((o) => o.getAttribute('value'))).toEqual(['', 'table', 'mago']);
    const magoOption = options.find((o) => o.getAttribute('value') === 'mago') as HTMLOptionElement;
    expect(magoOption.disabled).toBe(true);
    expect(magoOption.className).toContain('mago-disabled');
    expect(magoOption.getAttribute('title')).toBe(MAGO_DISABLED_TOOLTIP);
    expect(view.container.textContent).toContain('Project finance: not connected');
  });

  it('enables mago option when capability is active and connected', async () => {
    applyMagoCapability({ backends: [], mago: { enabled: true, installed: true, active: true, reason: '' } });
    (globalThis as { fetch: unknown }).fetch = jest.fn(((input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input), 'http://x');
      if (url.pathname.endsWith('/settings')) {
        return Promise.resolve(reply({ connected: { dispatch: true, ledger: true, finance: false, pasa: false, 'actors.table': true, 'actors.mago': true }, chainSettings: { LT: [], MT: [CHAIN_STEP] } }));
      }
      return serve(input, init);
    }) as never);
    await show();
    const magoOption = field('Decisions from')?.querySelector('option[value="mago"]') as HTMLOptionElement;
    expect(magoOption.disabled).toBe(false);
    resetMagoCapability();
  });
});

describe('tabs', () => {
  it('gives a stage that is not off a tab, and keeps the settings of one that is off', async () => {
    await show();
    expect(tabs()).toEqual(['run', 'LT', 'PASA', 'MT', 'ST']);
    await go('ST');
    await setValue(field('ST: Decides every'), '7');
    await go('run');
    await setValue(field('ST'), 'off');
    expect(tabs()).toEqual(['run', 'LT', 'PASA', 'MT']);
    expect(stored()).toEqual({ stages: { ST: 'off' }, timing: { ST: { every: 7 } } });
    // Without ST the expected price of LT is made by the rules of the market.
    await go('LT');
    expect(elsewhere()).toContain('Market rules');
    await go('run');
    await setValue(field('ST'), 'simulate');
    await go('LT');
    expect(elsewhere()).not.toContain('Market rules');
    await go('ST');
    expect(field('ST: Decides every')?.value).toBe('7');
  });

  it('falls back to the first screen when the tab of the project is not there', async () => {
    window.localStorage.setItem('ui:market:tab', '"MT"');
    window.localStorage.setItem(MARKET_SETTINGS_KEY, JSON.stringify({ stages: { MT: 'off' } }));
    await show();
    expect(field('First year')).not.toBeNull();
    expect(view.container.querySelector('[aria-current="page"]')?.getAttribute('data-subtab')).toBe('run');
  });

  it('is about every input card on one tab, whatever is on', () => {
    const shown = tabsOf({}).flatMap((t) => cardsOf(t, tabsOf({})).map((c) => c.id));
    expect([...shown].sort()).toEqual(marketCards().map((c) => c.id).sort());
    // Results of a stored run whose stages are off now are on the first screen; inputs of a stage that is off are not drawn.
    const off = tabsOf({ stages: { LT: 'off', PASA: 'off', MT: 'off', ST: 'off' } });
    expect(off).toEqual(['run']);
    expect(cardsOf('run', off).map((c) => c.id)).toEqual(marketCards().filter((c) => c.place === 'run' || ['side-by-side', 'three-ways', 'policies', 'contracts', 'tariffs'].includes(c.id)).map((c) => c.id));
  });

  it('shows the years between two decisions on the tab of LT, and what is different when it is optimised', async () => {
    window.localStorage.setItem(MARKET_SETTINGS_KEY, JSON.stringify({ stages: { LT: 'optimise' } }));
    await show();
    await go('LT');
    expect(view.container.textContent).toContain('no company decides in it');
    // The limits on new capacity are in the Expansion of each part with plants; here is only the way to them.
    expect(elsewhere()).toContain('Component → Generation → Expansion Component → Renewables → Expansion Component → Storage → Expansion Limits on new capacity');
    await click(button(view.container, 'Component → Storage → Expansion'));
    expect(openedFunctions).toEqual(['storage/expansion']);
    expect(field('LT: Looks further ahead')).toBeNull();
    expect(field('Solve the years')?.value).toBe('yearly');
    await setValue(field('Solve the years'), 'whole');
    expect(stored().ltPlan).toBe('whole');
    expect(button(view.container, 'Add year')).toBeNull();
    await setValue(field('LT: Decides every'), '5');
    await click(button(view.container, 'Add year'));
    await setValue(field('Run year 1: year'), '1');
    await setValue(field('Run year 1: stands for'), '4');
    expect(view.container.textContent).toContain('together they stand for 4 of 5 years');
    expect(stored()).toEqual({ stages: { LT: 'optimise' }, ltPlan: 'whole', timing: { LT: { every: 5 } }, years: [{ year: 1, standsFor: 4 }] });
    await click(button(view.container.querySelector('[data-tab="LT"]') as HTMLElement, 'Remove'));
    expect(stored().years).toBeUndefined();
  });

  it('shows the cards about rules, companies, contracts and policies at their own function, and names them here', async () => {
    window.localStorage.setItem(MARKET_SETTINGS_KEY, JSON.stringify({ stages: { LT: 'optimise' } }));
    await show();
    expect(elsewhere()).toContain('Market → Policy → Support Policies');
    await click(button(view.container, 'Market → Market → Contracts'));
    expect(openedFunctions).toEqual(['market/contracts']);
    await view.unmount();
    for (const home of new Set(marketCards().flatMap((c) => c.home ?? []))) {
      await show(home);
      const titles = Array.from(view.container.querySelectorAll('section[aria-label]')).map((x) => x.getAttribute('aria-label'));
      expect(titles).toEqual(expect.arrayContaining(marketCards().filter((c) => c.home === home && c.place === 'inputs').map((c) => c.title)));
      await view.unmount();
    }
    // What companies do in LT is not used while LT is optimised: the page says so instead of hiding the card.
    await show('market/companies');
    expect(view.container.querySelector('[aria-label="Company rules of LT"]')?.textContent).toContain('Used only while LT is simulated');
  });

  it('asks for the order only where it changes something', async () => {
    await show();
    expect(field('Order of the years')?.value).toBe('loop');
    await setValue(field('Order of the years'), 'once');
    expect(stored()).toEqual({ order: 'once' });
    await setValue(field('LT'), 'off');
    expect(field('Order of the years')).toBeNull();
  });
});

describe('policy sets to compare', () => {
  it('states one set as the policy and several as a list, and compares the runs that a start made', async () => {
    await show();
    expect(field('Policy set: none')?.checked).toBe(true);
    await click(field('Policy set: cfd'));
    expect(stored()).toEqual({ policies: ['', 'cfd'] });
    expect(button(view.container, 'Run 2 policy sets')).not.toBeNull();
    run = { ...base, status: 'done', together: ['r1', 'r2'] };
    second = { ...base, run: 'r2', title: 'with cfd', status: 'queued', done: 0 };
    await click(button(view.container, 'Run 2 policy sets'));
    await wait();
    expect(last('/runs/r1')).toBeTruthy();
    expect(calls.find((c) => c.path === '/runs' && c.method === 'POST')?.body?.settings).toMatchObject({ policy: null, policies: ['', 'cfd'] });
    expect(view.container.textContent).toContain('Waiting for the run before it');
    expect([field('Compare two days')?.checked, field('Compare with cfd')?.checked]).toEqual([true, true]);
    await click(button(view.container, 'Compare runs'));
    await wait();
    expect(last('/baseline/side-by-side').body).toEqual({ runs: ['r1', 'r2'] });
    const card = view.container.querySelector('[aria-label="Runs side by side"]') as HTMLElement;
    expect(card.textContent).toContain('System costcurrency1020');
    await setValue(field('Year of the comparison'), '2030');
    for (const said of ['windMW100150', 'P1ANeeded pricecurrency/MWh60-', 'P1AWACC after tax%5-', 'not the same sheets']) expect(card.textContent).toContain(said);
    await click(field('Policy set: none'));
    expect(stored()).toEqual({ policy: 'cfd' });
    await click(field('Policy set: cfd'));
    expect(stored()).toEqual({});
  });
});

describe('runs', () => {
  it('shows why a run is refused, and opens one that starts', async () => {
    refused = 'RAGNAROK_SimMarket, row 2: value is blank';
    await show();
    await click(button(view.container, 'Run'));
    expect(view.container.querySelector('[role="alert"]')?.textContent).toBe(refused);
    refused = null;
    await setValue(field('Title of the run'), 'two days');
    await click(button(view.container, 'Run'));
    await wait();
    expect(last('/runs/r1')).toBeTruthy();
    expect(view.container.textContent).toContain('3 of 5');
  });

  it('asks again while a run works, and stops asking when it is done', async () => {
    jest.useFakeTimers();
    await show();
    const asked = () => calls.filter((c) => c.path === '/runs').length;
    const before = asked();
    run = { ...base, status: 'done', done: 5 };
    await act(async () => { jest.advanceTimersByTime(2000); });
    await wait();
    expect(asked()).toBe(before + 1);
    expect(view.container.textContent).toContain('Done');
    await act(async () => { jest.advanceTimersByTime(20000); });
    expect(asked()).toBe(before + 1);
  });

  it('stops a run at work and goes on with one that stopped', async () => {
    await show();
    expect(button(view.container, 'Delete')).toBeNull();
    run = { ...base, status: 'stopped' };
    await click(button(view.container, 'Stop'));
    await wait();
    expect(last('/runs/r1/stop').method).toBe('POST');
    await click(button(view.container, 'Continue'));
    expect(last('/runs/r1/continue').method).toBe('POST');
  });
});

describe('an open run', () => {
  beforeEach(async () => {
    run = { ...base, status: 'failed', error: 'step 4: dispatch is short' };
    window.localStorage.setItem('ui:market:run', '"r1"');
    await show();
  });

  it('shows the error, each remark once, and a card per part', () => {
    const text = view.container.textContent ?? '';
    expect(text).toContain('step 4: dispatch is short');
    expect(text.split(NOTE).length).toBe(2);
    expect(text).toContain('(LT 2030-01-01 and 1 more step(s))');
  });

  it('has the results of each stage on its tab, and those of all on the first screen', async () => {
    const seen: string[] = [];
    for (const t of tabs()) { await go(t ?? ''); seen.push(...cards()); }
    expect(seen.sort()).toEqual(marketCards().filter((c) => !c.home).map((c) => c.id).sort());
    expect(field('Run whose ST results are shown')?.value).toBe('r1');
  });

  it('shows what PASA found by region and month', async () => {
    await go('PASA');
    const card = view.container.querySelector('[aria-label="Adequacy (PASA)"]') as HTMLElement;
    expect(calls.some((c) => c.path === '/runs/r1/table' && c.query.get('table') === 'pasa')).toBe(true);
    for (const said of ['2031-01', 'S', '210', '2031-01-01 12:00', 'ns']) expect(card.querySelector('table')?.textContent).toContain(said);
  });

  it('reads decisions with their reasons by page and by actor', async () => {
    const card = view.container.querySelector('[aria-label="Decisions and reasons"]') as HTMLElement;
    expect(card.textContent).toContain('saving 40');
    await click(button(card, 'Later rows'));
    await wait();
    expect(last('/runs/r1/table').query.get('offset')).toBe('1');
    await setValue(card.querySelector('[aria-label="decisions: actor"]'), 'DC');
    await act(async () => { card.querySelector('form')?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })); });
    await wait();
    expect(Object.fromEntries(last('/runs/r1/table').query)).toEqual({ actor: 'DC', table: 'decisions', offset: '0' });
  });

  it('shows the statement of an actor and of a group with the same name, and books that do not add up', async () => {
    await view.unmount();
    await show('market/companies');
    const card = view.container.querySelector('[aria-label="Statements"]') as HTMLElement;
    expect(card.textContent).toContain('not finished');
    expect(card.textContent).toContain('Tariff300');
    await setValue(card.querySelector('[aria-label="Whose statement"]'), 'KHNP');
    expect(card.textContent).toContain('differ by 3');
    await setValue(card.querySelector('[aria-label="Whose statement"]'), 'parent:Kepco');
    expect(card.textContent).toContain('207');
    expect(card.textContent).toContain('Kepco, KHNP together');
  });
});

it('shows only the results of the stages that ran, and names the others', async () => {
  run = { ...base, status: 'done', stages: ['LT'], log: [base.log[0], { ...base.log[0], position: 1, stage: 'END', notes: ['closed'] }] };
  window.localStorage.setItem('ui:market:run', '"r1"');
  await show();
  expect(cards().slice(-1)).toEqual(['decisions']);
  await go('LT');
  expect(cards()).toContain('years');
  await go('ST');
  expect(view.container.textContent).toContain('ST did not run in two days');
  expect(cards()).not.toContain('prices');
  const text = view.container.textContent ?? '';
  await view.unmount();
  await show('market/companies');
  expect(text).toContain('PASA, MT, ST did not run');
  expect(text).toContain('closed (End of 2030)');
  const read = calls.filter((c) => c.path === '/runs/r1/table').map((c) => [c.query.get('table'), c.query.get('kind')].filter(Boolean).join(' '));
  expect(read).toEqual(expect.arrayContaining(['decisions build', 'retirements', 'decisions retire', 'project_finance', 'fleet', 'loans']));
  expect(read).not.toContain('prices');
});

it('says why a statement has no income and shows no balance then', async () => {
  run = { ...base, status: 'done', stages: ['LT'] };
  statements.note = 'ST did not run';
  window.localStorage.setItem('ui:market:run', '"r1"');
  await show('market/companies');
  statements.note = null;
  const card = view.container.querySelector('[aria-label="Statements"]') as HTMLElement;
  expect(card.textContent).toContain('ST did not run.');
  expect(card.textContent).not.toContain('Closing');
});

it('daily prices keep a gap where a place has none', () => {
  const day = base.log[2];
  const found = dailyPrices([...base.log, { ...day, start: '2031-01-01T00:00:00', info: { price: { '': 50 } } }]);
  expect(found).toEqual({ days: ['2030-01-01', '2031-01-01'], places: ['', 'N', 'S'], rows: [{ N: 40, S: 80 }, { '': 50 }] });
  expect((priceOption(found)?.series as { name: string; data: unknown[] }[]).map((s) => [s.name, s.data])).toEqual([['System', [null, 50]], ['N', [40, null]], ['S', [80, null]]]);
});
