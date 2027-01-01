/** The game card: the count before a start, what is sent, progress and stop, and the answer with its limits. */
import React from 'react';
import { afterEach, beforeEach, expect, it } from '@jest/globals';
import { applyMagoCapability, MAGO_DISABLED_TOOLTIP, resetMagoCapability } from 'app/project_settings/logic/magoCapability';
import { button, click, mount, setValue, settle, stubFetch, type Mounted } from 'app/testing/dom';
import type { MarketRun } from 'app/market_cards/api';
import type { Game, GameCount, Profile } from './api';
import { OffersGameCard } from './OffersGameCard';

const count: GameCount = { companies: { A: [0, 10, 20], B: [0, 10, 20] }, ask: 'round', combinations: 9, per_round: 4, rounds: 50, starts: 1, most: 10 };
const profile = (a: number, b: number, pa: number, pb: number, price: number): Profile => ({
  companies: [{ company: 'A', markup: a, payoff: pa }, { company: 'B', markup: b, payoff: pb }], price: { '': price }, cost: 1000, lost_mwh: 0,
});
const HOLDS = 'This holds for 2030-01-02 and the markups in the lists only.';
const done: Game = {
  game: 'g1', created: '', day: '2030-01-02', run: 'r1', status: 'done', error: null, count, done: 7, seconds: 7,
  result: {
    equilibria: [profile(20, 0, 800, 1200, 30)], complete: false, at_cost: profile(0, 0, 0, 0, 10), holds: HOLDS,
    starts: [{ start: '1', result: 'settled', rounds: 2, gain_left: 0, at: profile(20, 0, 800, 1200, 30), cycle: [] }],
  },
};
const runs = [{ run: 'r1', title: 'two days', done: 5, status: 'done' }, { run: 'r2', title: 'new', done: 0, status: 'running' }] as MarketRun[];

let view: Mounted;
let games: Game[];
beforeEach(() => {
  localStorage.clear();
  games = [];
  applyMagoCapability({ backends: [], mago: { enabled: true, installed: true, active: true, reason: '' } });
});
afterEach(async () => { resetMagoCapability(); await view.unmount(); });

const open = async () => {
  const calls = stubFetch((url: string) => {
    if (url.endsWith('/check')) return { json: { count } };
    if (url.endsWith('/stop')) { games = [{ ...games[0], status: 'stopped' }]; return { json: games[0] }; }
    return { json: { games, game: 'g1' } };
  });
  view = await mount(<OffersGameCard runs={runs} pollSeconds={1000} />);
  await settle();
  return calls;
};
const field = (label: string) => view.container.querySelector<HTMLInputElement>(`[aria-label="${label}"]`);

it('says how many dispatches it may take before it can start', async () => {
  localStorage.setItem('ragnarok:market:settings', JSON.stringify({ fromYear: 2030 }));
  const calls = await open();
  expect(Array.from(field('State before the day')?.querySelectorAll('option') ?? []).map((o) => o.textContent)).toEqual(['Opening state of the project', 'Run two days']);
  expect(button(view.container, 'Play')?.disabled).toBe(true);
  await setValue(field('State before the day'), 'r1');
  await setValue(field('Day of the game'), '2030-01-02');
  await setValue(field('Search'), 'round');
  await setValue(field('Least gain to move, currency a day'), '5');
  await click(button(view.container, 'Count dispatches'));
  await settle();
  expect(view.container.textContent).toContain('A: 0, 10, 20; B: 0, 10, 20. All combinations: 9. Searching by rounds: at most 4 more per round, for at most 50 rounds and 1 start(s). At most 10 dispatches');
  games = [{ ...done, status: 'running', result: null, done: 3 }];
  await click(button(view.container, 'Play, at most 10 dispatches'));
  await settle();
  const sent = calls.filter((c) => c.url.endsWith('/games') && 'day' in c.body).slice(-1)[0].body as Record<string, unknown>;
  expect(sent).toMatchObject({ run: 'r1', day: '2030-01-02', settings: { ask: 'round', gain: 5, turn: null }, runSettings: { fromYear: 2030 } });
  expect(JSON.parse(localStorage.getItem('ragnarok:market:game') ?? '')).toEqual({ ask: 'round', gain: 5 });
  expect(view.container.textContent).toContain('3 of at most 10');
  await click(button(view.container, 'Stop'));
  await settle();
  expect(view.container.textContent).toContain('Stopped');
  expect(button(view.container, 'Continue')).toBeTruthy();
});

it('shows the equilibrium against the day at cost, and for what it holds', async () => {
  games = [done];
  await open();
  await click(button(view.container, '2030-01-02'));
  const text = view.container.querySelector('[aria-label="Result of the game"]')?.textContent ?? '';
  expect(text).toContain('The search settled at A 20, B 0.');
  expect(text).toContain('Equilibrium 120, 8000, 1,200301,0000');
  expect(text).toContain('Everyone at cost0, 00, 0101,0000');
  expect(text).toContain(HOLDS);
});

it('says that it goes round, that it did not settle, and why there is no day at cost', async () => {
  const starts = [
    { start: '1', result: 'going round', rounds: 3, gain_left: 5, at: null, cycle: [profile(0, 10, 0, 0, 20), profile(10, 0, 0, 0, 20)] },
    { start: '2', result: 'not settled', rounds: 4, gain_left: 5, at: profile(10, 10, 1, 1, 20), cycle: [] },
  ];
  const refused: Profile = { companies: profile(0, 0, 0, 0, 0).companies, error: 'price 10 is below price_floor 15' };
  games = [{ ...done, result: { equilibria: [], complete: true, starts, at_cost: refused, holds: HOLDS } }];
  await open();
  await click(button(view.container, '2030-01-02'));
  const text = view.container.textContent ?? '';
  expect(text).toContain('No set of the listed markups is an equilibrium.');
  expect(text).toContain('The search goes round: A 0, B 10 > A 10, B 0 > and again.');
  expect(text).toContain('The search did not settle in 4 rounds; it stands at A 10, B 10.');
  expect(text).toContain('Everyone at costprice 10 is below price_floor 15');
});

it('grays out and disables all controls with tooltip when Mago is inactive, without calling listGames', async () => {
  resetMagoCapability();
  const calls = await open();
  expect(calls.filter((c) => c.url.includes('/api/market/games'))).toHaveLength(0);
  const banner = view.container.querySelector('.mago-disabled-banner');
  expect(banner?.textContent).toContain(MAGO_DISABLED_TOOLTIP);
  expect(banner?.textContent).toContain('flag: disabled');
  expect(banner?.textContent).toContain('package: not installed');
  expect(banner?.getAttribute('title')).toBe(MAGO_DISABLED_TOOLTIP);
  const fieldset = view.container.querySelector('fieldset.mago-disabled') as HTMLFieldSetElement | null;
  expect(fieldset).not.toBeNull();
  expect(fieldset?.disabled).toBe(true);
  expect(fieldset?.getAttribute('title')).toBe(MAGO_DISABLED_TOOLTIP);
  expect(field('State before the day')?.disabled).toBe(true);
  expect(field('Day of the game')?.disabled).toBe(true);
  expect(field('Search')?.disabled).toBe(true);
  expect(button(view.container, 'Count dispatches')?.disabled).toBe(true);
  expect(button(view.container, 'Play')?.disabled).toBe(true);
});
