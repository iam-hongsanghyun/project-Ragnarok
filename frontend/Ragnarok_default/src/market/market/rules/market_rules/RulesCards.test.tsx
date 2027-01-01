/** The two cards that choose rules: the two-region example chosen by hand gives its own sheets, what is not stated stays so, and an actor's row wins over its type's. */
import React, { act } from 'react';
import { readFileSync } from 'fs';
import { resolve } from 'path';
import { afterEach, beforeEach, expect, it } from '@jest/globals';
import { applyOps } from 'model/editor/sheetOps';
import type { GridRow } from 'app/types';
import { button, click, mount, setValue, settle, stubFetch, type Mounted } from 'app/testing/dom';
import type { CompanyRules } from 'market/market/companies/rulesApi';
import { ACTORS, MARKET, RULES, VALUES, type OnEdit } from 'app/market_cards/sheetRows';
import { CompanyRulesCard } from 'market/market/companies/CompanyRulesCard';
import { MarketRulesCard } from './MarketRulesCard';
import { entryOf, misfit } from './ruleEdits';

const REPO = resolve(process.cwd(), '../..');
const read = (path: string) => JSON.parse(readFileSync(resolve(REPO, path), 'utf-8'));
const example = read('docs/market-exchange/two_regions.json').sheets as Record<string, GridRow[]>;
const list = read('backend/app/exchange/market_names.json');
const names = { ...list, names: list.names.filter((n: { kind: string }) => n.kind !== 'rows') };

const rule = (name: string, decision: string, values: CompanyRules['rules'][0]['values']) => ({ rule: name, decision, about: `About ${name}.`, source: 'pack', values, reads: [] });
const MONEY = ['currency/MWh'];
const answer: CompanyRules = {
  connected: true, why: null, missing: [],
  decisions: [{ stage: 'LT', decision: 'build' }, { stage: 'LT', decision: 'retire' }, { stage: 'MT', decision: 'outage' }, { stage: 'ST', decision: 'demand' }, { stage: 'ST', decision: 'offer' }],
  rules: [
    rule('best_margin_over_needed_price', 'build', [{ name: 'projects_a_year', unit: ['-'], many: false, about: '' }]),
    rule('month_of_lowest_margin', 'outage', [{ name: 'months', unit: ['month'], many: false, about: '' }]),
    rule('go_where_it_was_cheaper', 'demand', [{ name: 'least_saving', unit: MONEY, many: false, about: '' }]),
    rule('offer_at_cost', 'offer', []),
    rule('offer_for_profit', 'offer', [{ name: 'markup', unit: MONEY, many: true, about: '' }, { name: 'trying', unit: ['0-1', '%'], many: false, about: '' }]),
  ],
};

let view: Mounted;
let sheets: Record<string, GridRow[]>;
let company: CompanyRules;
beforeEach(() => { localStorage.clear(); company = answer; });
afterEach(async () => { await view.unmount(); });

const show = async (Card: typeof MarketRulesCard, start: Record<string, GridRow[]>) => {
  sheets = start;
  function Held() {
    const [model, setModel] = React.useState(start);
    const onEdit: OnEdit = async (sheet, ops) => { sheets = { ...sheets, [sheet]: applyOps(sheets[sheet] ?? [], ops) }; setModel(sheets); };
    return <Card model={model} onEdit={onEdit} />;
  }
  const calls = stubFetch((url) => ({ json: url.endsWith('/companies') ? company : names }));
  view = await mount(<Held />);
  await settle();
  await settle();
  return calls;
};
const field = (label: string) => view.container.querySelector<HTMLInputElement>(`[aria-label="${label}"]`);
const text = () => view.container.textContent ?? '';
const type = async (label: string, value: string) => {
  await setValue(field(label), value);
  await act(async () => { field(label)?.dispatchEvent(new FocusEvent('focusout', { bubbles: true })); });
  await settle();
};

it('states the market of the example, and nothing else', async () => {
  await show(MarketRulesCard, { [ACTORS]: example[ACTORS] });
  expect(text()).toContain('No run starts until these are stated: price_rule, constrained_on, constrained_off, buyer.');
  expect(field('price_rule')?.value).toBe('');
  expect(field('price_cap')?.value).toBe('');
  expect(Array.from(field('buyer')?.querySelectorAll('option') ?? []).map((o) => o.textContent)).toEqual(['Not stated', ...example[ACTORS].map((r) => r.actor)]);
  for (const row of example[MARKET]) await setValue(field(String(row.name)), String(row.value));
  expect(sheets[MARKET]).toEqual(example[MARKET]);
  expect(text()).not.toContain('No run starts until');
});

it('keeps every dated row, refuses what does not fit and leaves unknown rows and columns alone', async () => {
  await show(MarketRulesCard, {
    [MARKET]: [
      { name: 'price_cap', value: 500, unit: 'KRW/MWh', from_date: '2031-01-01', mine: 'x' }, { name: 'price_cap', value: 300 }, { name: 'my_note', value: 'hello' },
      { name: 'price_rule', value: 'nodal' }, { name: 'reserve.fast.fraction', value: 0.1 },
    ],
  });
  expect(field('price_cap')?.value).toBe('300');
  expect(field('price_cap from 2031-01-01')?.value).toBe('500');
  expect(text()).toContain('nodal is not one of uniform, zonal');
  expect(field('Reserve product fast')).toBeTruthy();
  expect(field('reserve.fast.fraction')?.value).toBe('0.1');
  await type('price_cap from 2031-01-01', 'high');
  expect(text()).toContain('high is not a number');
  expect(sheets[MARKET][0].value).toBe(500);
  await type('price_cap from 2031-01-01', '450');
  expect(sheets[MARKET][0]).toEqual({ name: 'price_cap', value: 450, unit: 'KRW/MWh', from_date: '2031-01-01', mine: 'x' });
  await click(field('Another value of price_cap from a date'));
  expect(field('New value of price_cap')?.disabled).toBe(true);
  await setValue(field('New date of price_cap'), '2032-01-01');
  await type('New value of price_cap', '700');
  expect(sheets[MARKET][5]).toEqual({ name: 'price_cap', value: 700, unit: 'currency/MWh', from_date: '2032-01-01' });
  expect(field('Other rows')?.textContent).toContain('my_note');
  await click(field('Remove price_cap'));
  expect(sheets[MARKET].map((r) => r.name)).toEqual(['price_cap', 'my_note', 'price_rule', 'reserve.fast.fraction', 'price_cap']);
});

it('chooses the rules and values of the example', async () => {
  await show(CompanyRulesCard, { [ACTORS]: example[ACTORS] });
  for (const { applies_to, decision, rule: name } of example[RULES]) {
    const label = `${String(decision)[0].toUpperCase()}${String(decision).slice(1)} of ${applies_to}`;
    await setValue(field('Rules for'), String(applies_to));
    await setValue(field(`Rule: ${label}`), String(name));
    const value = example[VALUES].find((v) => v.applies_to === applies_to && v.decision === decision);
    if (!value) throw new Error('the example has a value for each rule');
    await type(`${value.name}: ${label}`, String(value.value));
    await type(`Source of ${value.name}: ${label}`, String(value.source));
  }
  expect(sheets[RULES]).toEqual(example[RULES]);
  expect(sheets[VALUES]).toEqual(example[VALUES]);
  expect(field('Rules that hold')?.textContent).toContain('GenAOutage (MT)month_of_lowest_margintype generatoryes');
  expect(text()).toContain('No rule is offered for: retire (LT).');
});

it('lets an actor differ from its type, and a list grow and shrink', async () => {
  await show(CompanyRulesCard, {
    [ACTORS]: example[ACTORS],
    [RULES]: [{ applies_to: 'generator', stage: 'ST', decision: 'offer', rule: 'offer_for_profit', note: 'keep' }],
    [VALUES]: [
      { applies_to: 'generator', decision: 'offer', name: 'markup/1', value: 0, unit: 'currency/MWh' }, { applies_to: 'generator', decision: 'offer', name: 'markup/2', value: 5, unit: 'currency/MWh' },
      { applies_to: 'generator', decision: 'offer', name: 'old', value: 9, unit: '-' },
    ],
  });
  expect(text()).toContain('offer_for_profit does not ask for this.');
  await click(button(view.container, 'GenA'));
  expect(text()).toContain('Row of type generator');
  expect(text()).toContain('From type generator: 0 currency/MWh, 5 currency/MWh.');
  await type('Add to markup: Offer of GenA', '0');
  await type('Add to markup: Offer of GenA', '20');
  expect(sheets[VALUES].slice(3).map((r) => [r.applies_to, r.name, r.value])).toEqual([['GenA', 'markup/1', 0], ['GenA', 'markup/2', 20]]);
  await click(field('Remove markup/1: Offer of GenA'));
  expect(sheets[VALUES].slice(3).map((r) => [r.applies_to, r.name, r.value])).toEqual([['GenA', 'markup/2', 20]]);
  await type('trying: Offer of GenA', '0.1');
  expect(text()).toContain('State the unit first: 0-1 or %');
  expect(sheets[VALUES]).toHaveLength(4);
  await click(field('On: Offer of GenA'));
  expect(sheets[RULES]).toEqual([
    { applies_to: 'generator', stage: 'ST', decision: 'offer', rule: 'offer_for_profit', note: 'keep' },
    { applies_to: 'GenA', stage: 'ST', decision: 'offer', rule: 'offer_for_profit', active: 'no' },
  ]);
  await setValue(field('Rule: Offer of GenA'), '');
  expect(sheets[RULES]).toHaveLength(1);
});

it('says what is missing and, without the pack, what is not connected, with the rows still there', async () => {
  company = { ...answer, connected: false, why: 'mago-ragnarok is not installed.', rules: [], missing: ['RAGNAROK_SimRuleValues: no markup'] };
  const calls = await show(CompanyRulesCard, {
    [ACTORS]: example[ACTORS], [RULES]: example[RULES], [VALUES]: [...example[VALUES], { applies_to: 'Gone', decision: 'offer', name: 'markup', value: 1 }],
  });
  expect(calls[0].body.sheets).toMatchObject({ [RULES]: example[RULES] });
  expect(text()).toContain('mago-ragnarok is not installed.');
  expect(text()).toContain('RAGNAROK_SimRuleValues: no markup');
  expect(text()).toContain('month_of_lowest_margin (not offered)');
  expect(field('months: Outage of generator')?.value).toBe('1');
  expect(field('Other rows')?.textContent).toContain('Gone');
});

it('knows the names and limits of the list', () => {
  expect(entryOf(names.names, 'reserve.fast.direction')?.name).toBe('reserve.direction');
  expect(entryOf(names.names, 'reserve.direction')).toBeUndefined();
  expect(entryOf(names.names, 'reserve.fast.minStableLoad')).toBeUndefined();
  const least = entryOf(names.names, 'reserve.minStableLoad');
  expect(least && [misfit(least, 0), misfit(least, 0.5), misfit(least, '')]).toEqual(['0 must be above 0 and below 1', null, null]);
});
