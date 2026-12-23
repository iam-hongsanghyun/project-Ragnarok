/** The Actor market tab: settings as a project key, check, start, follow, stop, continue, and the cards of a run. */
import React, { act } from 'react';
import { afterEach, beforeEach, describe, expect, it, jest } from '@jest/globals';
import { button, click, mount, setValue, settle, type Mounted } from 'shared/testing/dom';
import { MARKET_SETTINGS_KEY, type MarketRunDetail } from './api';
import { MARKET_CARDS } from './cards';
import { MarketSimView } from './MarketSimView';
import { dailyPrices, priceOption } from './PricesCard';

jest.mock('shared/echarts/useEChart', () => ({ useEChart: () => ({ current: null }) }));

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

const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, statusText: '', json: async () => body }) as Response;

function serve(input: RequestInfo | URL, init?: RequestInit): Promise<Response> {
  const url = new URL(String(input), 'http://x');
  const path = url.pathname.replace('/api/market', '');
  const method = init?.method ?? 'GET';
  calls.push({ method, path, query: url.searchParams, body: init?.body ? JSON.parse(String(init.body)) : null });
  if (path === '/settings') return Promise.resolve(reply({ connected: { dispatch: true, ledger: true, finance: false, pasa: false, 'actors.table': true, 'actors.mago': false } }));
  if (path === '/check') return Promise.resolve(reply({ ok: false, problems: ['seed: is not set'], notes: ['2 days'], tables: { RAGNAROK_SimActors: 4 }, steps: null, connected: { dispatch: true } }));
  if (path === '/rules') {
    return Promise.resolve(reply({ groups: [{ group: 'price', title: 'Price' }], names: [{ name: 'price_cap', group: 'price', kind: 'number', unit: 'currency/MWh', about: 'Highest price.' }] }));
  }
  if (path === '/rules/companies') return Promise.resolve(reply({ connected: true, why: null, decisions: [], rules: [], missing: [] }));
  if (path === '/policies') return Promise.resolve(reply({ groups: [], blocks: [], instruments: [], targets: [], contracts: [], actors: [], plants: [], regions: [], region_columns: [], region_hint: null, look: null, sets: [], asks: [], policy: '', year: null, rows: [], projects: [], unreached: [], problems: [] }));
  if (path === '/project-finance/formulas') return Promise.resolve(reply({ kinds: {}, seen: {}, formulas: [] }));
  if (path === '/games') return Promise.resolve(reply({ games: [] }));
  if (path === '/runs' && method === 'POST') return Promise.resolve(refused ? reply({ detail: refused }, 422) : reply(run));
  if (path === '/runs') return Promise.resolve(reply({ runs: [run] }));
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
const stored = () => JSON.parse(window.localStorage.getItem(MARKET_SETTINGS_KEY) ?? 'null');
const show = async () => {
  view = await mount(<MarketSimView model={{ RAGNAROK_SimPolicies: [{ policy: 'cfd' }, { policy: 'cfd' }, { policy: 'loans' }] }} onEdit={async () => undefined} pollSeconds={2} />);
  for (let i = 0; i < 5; i += 1) await settle();
};
const wait = async () => { for (let i = 0; i < 5; i += 1) await settle(); };

beforeEach(() => {
  window.localStorage.clear();
  run = base;
  calls = [];
  refused = null;
  (globalThis as { fetch: unknown }).fetch = jest.fn(serve as never);
});
afterEach(async () => { jest.useRealTimers(); await view?.unmount(); });

describe('settings', () => {
  it('checks the inputs after an edit of a rule has reached the session', async () => {
    let arrive = () => {};
    const edits: unknown[] = [];
    const onEdit = (sheet: string, ops: unknown[]) => { edits.push([sheet, ops]); return new Promise<void>((done) => { arrive = done; }); };
    view = await mount(<MarketSimView model={{}} onEdit={onEdit} pollSeconds={2} />);
    await wait();
    await click(view.container.querySelector('summary'));
    await setValue(field('price_cap'), '500');
    await act(async () => { field('price_cap')?.dispatchEvent(new FocusEvent('focusout', { bubbles: true })); });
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
    await setValue(field('Days'), 'periods');
    await click(button(view.container, 'Add period'));
    await setValue(field('Period 1: from'), '01-01');
    await setValue(field('Period 1: weight'), '182.5');
    await setValue(field('Policy'), 'loans');
    expect(stored()).toEqual({ fromYear: 2030, seed: 0, days: 'periods', periods: [{ from: '01-01', weight: 182.5 }], policy: 'loans' });
    await setValue(field('First year'), '');
    expect(stored().fromYear).toBeUndefined();
    await click(button(view.container, 'Check inputs'));
    expect(last('/check').body?.settings).toEqual({
      stages: null, order: null, timing: null, years: null,
      fromYear: null, toYear: null, days: 'periods', periods: [{ from: '01-01', weight: 182.5 }], seriesYear: null, policy: 'loans', seed: 0, actors: null,
    });
    expect(view.container.textContent).toContain('seed: is not set');
    await setValue(field('Seed'), '3'); // the check no longer fits
    expect(view.container.textContent).not.toContain('seed: is not set');
  });

  it('gives each stage one of three ways, and asks only for what those that are not off need', async () => {
    await show();
    await setValue(field('Days'), 'all');
    for (const s of ['LT', 'PASA', 'MT', 'ST']) expect(field(s)?.value).toBe('simulate');
    await setValue(field('ST'), 'off');
    expect(stored()).toEqual({ days: 'all', stages: { ST: 'off' } });
    expect(field('Days')).toBeNull();
    await setValue(field('LT'), 'optimise');
    await setValue(field('MT'), 'off');
    expect(field('Decisions from')).not.toBeNull();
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

  it('offers only the connected sources of decisions', async () => {
    await show();
    expect(Array.from(field('Decisions from')?.querySelectorAll('option') ?? []).map((o) => o.getAttribute('value'))).toEqual(['', 'table']);
    expect(view.container.textContent).toContain('Project finance: not connected');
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
    for (const c of MARKET_CARDS.filter((m) => m.place === 'run')) expect(view.container.querySelector(`[aria-label="${c.title}"]`)).not.toBeNull();
  });

  it('shows what PASA found by region and month', () => {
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
  const cards = MARKET_CARDS.filter((m) => m.place === 'run' && view.container.querySelector(`[aria-label="${m.title}"]`)).map((m) => m.id);
  expect(cards).toEqual(['years', 'decisions', 'statement']);
  const text = view.container.textContent ?? '';
  expect(text).toContain('PASA, MT, ST did not run');
  expect(text).toContain('closed (End of 2030)');
  const read = calls.filter((c) => c.path === '/runs/r1/table').map((c) => [c.query.get('table'), c.query.get('kind')].filter(Boolean).join(' '));
  expect(read).toEqual(expect.arrayContaining(['decisions build', 'decisions retire', 'project_finance', 'fleet', 'loans']));
  expect(read).not.toContain('prices');
});

it('says why a statement has no income and shows no balance then', async () => {
  run = { ...base, status: 'done', stages: ['LT'] };
  statements.note = 'ST did not run';
  window.localStorage.setItem('ui:market:run', '"r1"');
  await show();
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
