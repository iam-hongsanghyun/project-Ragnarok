/** PoliciesCard with an answer of the server (policies.fixture.json, kept up to date by backend/tests/policy/test_market_policies.py): every choice is planned there, and its edits go through `onEdit`. */
import React, { act } from 'react';
import { readFileSync } from 'fs';
import { resolve } from 'path';
import { afterEach, beforeEach, expect, it } from '@jest/globals';
import { applyOps } from 'model/editor/sheetOps';
import type { GridRow } from 'app/types';
import { button, click, mount, setValue, settle, stubFetch, type Mounted } from 'app/testing/dom';
import type { MarketSettings } from 'market/structure/stages/market_clock/api';
import type { Plan, Policies } from './api';
import { PoliciesCard } from './PoliciesCard';

const SHEET = 'RAGNAROK_SimPolicies';
const fixture = JSON.parse(readFileSync(resolve(process.cwd(), 'src/market/policy/support/market_policies/policies.fixture.json'), 'utf-8')) as { sheets: Record<string, GridRow[]>; answer: Policies };
const no = { needed_price: null, expected_price: null, equity_profit: null, debt_share: null, loan_rate: null, tenor: null, dscr: null };
const OPTIONS = [
  { ...no, combination: 'investment_subsidy + carbon_price', available: 'yes', why: null, if_refused: null, needs_bid: 'investment_subsidy', buildable_mw: 100, break_even_bid: 57610.5, bid_unit: 'currency/MW', highest_bid: 90000, pays: 'own_bid', profit_per_bid_unit: 0.84, bid_profit_linear: 'no', equity_profit_at_decision: 10390, needed_price: 45.5, expected_price: 50, equity_profit: 12345, debt_share: 0.6 },
  { ...no, combination: 'none', available: 'no', why: 'guarantee is missing', if_refused: 'carbon_price', needs_bid: null, buildable_mw: 0 },
  { ...no, combination: 'ppa', available: 'yes', why: null, if_refused: null, needs_bid: null, buildable_mw: 100, buyer: 'Factory', contract_price: 83, contract_mw: 50, contract_mwh: 219000, certificate_price: 7 },
];
const registry = {
  kinds: { definition: 'true by definition' }, seen: {},
  formulas: [{ id: 'public_connection', name: 'Net investment', formula: 'I - s', says: 'The state pays a part.', kind: 'definition', symbols: '', references: [], no_reference: 'Bookkeeping.' }],
};

let view: Mounted;
let sheets: Record<string, GridRow[]>;
let settings: MarketSettings;
let answer: Policies;
let plan: (body: Record<string, unknown>) => Partial<Plan> | string;
let edits: unknown[];
let calls: ReturnType<typeof stubFetch>;
beforeEach(() => { localStorage.clear(); edits = []; answer = fixture.answer; settings = { fromYear: 2030, policy: 'K0' }; plan = () => ({}); });
afterEach(async () => { await view.unmount(); });

const show = async (start = fixture.sheets) => {
  sheets = start;
  calls = stubFetch((url, body) => {
    if (url.endsWith('/formulas')) return { json: registry };
    if (url.endsWith('/compare')) return { json: { year: 2030, money: { terms: 'real' }, projects: [] } };
    if (url.endsWith('/options')) return { json: { options: OPTIONS } };
    if (!url.endsWith('/plan')) return { json: { ...answer, policy: body.policy, rows: body.policy === answer.policy ? answer.rows : [] } };
    const made = plan(body);
    return typeof made === 'string' ? { status: 422, json: { detail: made } } : { json: { sheet: SHEET, ops: [], notes: [], policy: 'K0', ...made } };
  });
  function Held() {
    const [model, setModel] = React.useState(start);
    const [now, setNow] = React.useState(settings);
    return (
      <PoliciesCard
        model={model} settings={now} saved={async () => undefined} onSettings={(s) => { settings = s; setNow(s); }}
        onEdit={async (sheet, ops) => { edits.push(ops); sheets = { ...sheets, [sheet]: applyOps(sheets[sheet] ?? [], ops) }; setModel(sheets); }}
      />
    );
  }
  view = await mount(<Held />);
  await wait();
};
const wait = async () => { for (let i = 0; i < 4; i += 1) await settle(); };
const at = <T extends HTMLElement = HTMLInputElement>(label: string) => view.container.querySelector<T>(`[aria-label="${label}"]`);
const text = () => view.container.textContent ?? '';
const planned = () => calls.filter((c) => c.url.endsWith('/plan')).map((c) => ({ kind: c.body.kind, ...(c.body.choice as object) }));
const type = async (label: string, value: string) => {
  await setValue(at(label), value);
  await act(async () => { at(label)?.dispatchEvent(new FocusEvent('focusout', { bubbles: true })); });
  await wait();
};

it('shows every instrument by group with its formula, what holds and why, and what is missing', async () => {
  await show();
  for (const g of answer.groups) expect(text()).toContain(g.title);
  for (const b of answer.blocks) expect(at(b.title)).toBeTruthy();
  expect(text()).toContain('Row 2, for the project itself (pv); narrower than row 1');
  expect(text()).toContain('Row 1, for all');
  expect(text()).toContain('Loan terms stated (pv): needs Guarantee, Guarantee spread, Guarantee dscr, Guarantee default, Guarantee loss, Guarantee risk price.');
  expect(text()).toContain('Loan terms from risk (pv2): needs Guarantee, Guarantee risk price. Does not use Guarantee spread, Guarantee default, Guarantee loss.');
  expect(text()).toContain('Still missing for pv2: Guarantee.');
  expect(at('Other rows')?.textContent).toContain('grid_fee');
  expect(at('On: Guarantee for all')?.checked).toBe(false);
  expect(at('On: Guarantee risk price for all')?.checked).toBe(true);
  await click(at('About Net investment'));
  expect(text()).toContain('I - s');
  // of the plants only what a target needs is sent
  expect(calls.find((c) => c.url.endsWith('/policies'))?.body).toMatchObject({ policy: 'K0', year: 2030, sheets: { generators: [{ name: 'old', carrier: 'coal', bus: 'N', owner: 'Wind' }, { name: 'old2' }], buses: [{ province: 'north' }, {}] } });
});

it('sends a value to be planned and makes the edits; what is refused stays with its reason', async () => {
  plan = () => ({ ops: [{ op: 'set', row: 1, column: 'value', value: 0.25 }] });
  await show();
  await type('Investment subsidy for pv', '0.25');
  expect(planned()).toEqual([{ kind: 'values', policy: 'K0', applies_to: 'pv', region: '', from_year: '', values: { investment_subsidy: '0.25' }, units: { investment_subsidy: '0-1' } }]);
  expect(sheets[SHEET][1]).toEqual({ ...fixture.sheets[SHEET][1], value: 0.25 });
  expect(sheets[SHEET][0]).toBe(fixture.sheets[SHEET][0]);
  plan = () => 'investment_subsidy: 80 must be 0 or more and 1 or less';
  await type('Investment subsidy for all', '80');
  expect(at('Investment subsidy for all')?.value).toBe('80');
  expect(text()).toContain('must be 0 or more and 1 or less');
  expect(edits).toHaveLength(1);
});

it('switches a block or a part, moves it and removes it', async () => {
  await show();
  await click(at('On: Guarantee risk price for all'));
  await click(at('On: Guarantee for all'));
  await setValue(at<HTMLSelectElement>('Target: Investment subsidy for pv') as unknown as HTMLSelectElement, 'solar');
  await type('To year: Investment subsidy for pv', '2035');
  await click(at('Remove Investment subsidy for pv'));
  await wait();
  const where = { policy: 'K0', applies_to: 'pv', region: '', from_year: '' };
  expect(planned()).toEqual([
    { kind: 'switch', policy: 'K0', applies_to: 'all', region: '', from_year: '', instrument: 'guarantee_risk_price', active: false },
    { kind: 'switch', policy: 'K0', applies_to: 'all', region: '', from_year: '', instrument: 'guarantee', active: true },
    { kind: 'move', ...where, instrument: 'investment_subsidy', to: { applies_to: 'solar' } },
    { kind: 'move', ...where, instrument: 'investment_subsidy', to: { to_year: '2035' } },
    { kind: 'values', ...where, values: { investment_subsidy: null } },
  ]);
});

it('states a block for another target, with choices from the project', async () => {
  await show();
  await click(at('Add Long contract'));
  const target = at<HTMLSelectElement>('Target: Long contract for all');
  expect(Array.from(target?.querySelectorAll('option') ?? []).map((o) => o.value)).toEqual(['all', 'solar', 'coal', 'entrant', 'finance', 'Sun', 'Wind', 'Bank', 'pv', 'pv2', 'old', 'old2']);
  await setValue(target, 'Sun');
  await type('From year: Long contract for Sun', '2031');
  await setValue(at('Long contract for Sun from 2031'), 'auction');
  await wait();
  expect(planned()).toEqual([{ kind: 'values', policy: 'K0', applies_to: 'Sun', region: '', from_year: '2031', to_year: '', leave_out: '', values: { long_contract: 'auction' }, units: { long_contract: 'contract' } }]);
  // what acts only when something is financed says so, and offers no plant
  await click(at('Add Base rate'));
  expect(Array.from(at('Target: Base rate for all')?.querySelectorAll('option') ?? []).map((o) => o.value)).not.toContain('old');
  expect(at('Base rate')?.textContent).toContain('does not reach plants that already stand');
});

it('chooses regions, and shows whom a row reaches so that single ones can be left out', async () => {
  await show();
  const place = 'Carbon price for all in north';
  expect(at(`Reaches: ${place}`)?.textContent).toContain('Reaches 2 projects and 1 plant that stands, 1 left out');
  expect(at(`Reach plant old2: ${place}`)?.checked).toBe(false);
  expect(at('Reaches: Investment subsidy for all')?.textContent).toContain('pv: row 2 holds here, it is narrower');
  await click(at(`Region south: ${place}`));
  await click(at(`Reach plant old: ${place}`));
  await click(at(`Reach plant old2: ${place}`));
  await setValue(at(`Also for: ${place}`), 'solar');
  await wait();
  const where = { kind: 'move', policy: 'K0', applies_to: 'all', region: 'north', from_year: '', instrument: 'carbon_price' };
  expect(planned()).toEqual([
    { ...where, to: { region: 'north, south' } }, { ...where, to: { leave_out: 'old2, old' } }, { ...where, to: { leave_out: '' } }, { ...where, to: { applies_to: 'solar' }, also: true },
  ]);
  expect(text()).toContain('old (stands)');
});

it('shows whom a new target would reach before it has a value', async () => {
  answer = { ...fixture.answer, look: [{ name: 'pv', kind: 'project', out: false }, { name: 'old', kind: 'plant', out: false }], region_hint: 'Fill a column of buses.' };
  await show();
  await click(at('Add Long contract'));
  await click(at('Region south: Long contract for all'));
  await wait();
  const place = 'Long contract for all in south';
  expect(calls.filter((c) => c.body?.look).map((c) => c.body.look)).toEqual(['', 'south'].map((region) => ({ instrument: 'long_contract', applies_to: 'all', region, leave_out: '' })));
  expect(at(`Region: ${place}`)?.textContent).toContain('Fill a column of buses.');
  await click(at(`Reach plant old: ${place}`));
  await setValue(at(place), 'auction');
  await wait();
  expect(planned()).toEqual([{
    kind: 'values', policy: 'K0', applies_to: 'all', region: 'south', from_year: '', to_year: '', leave_out: 'old', values: { long_contract: 'auction' }, units: { long_contract: 'contract' },
  }]);
});

it('copies, renames with the run setting, and deletes a set', async () => {
  await show();
  plan = (body) => {
    const name = (body.choice as { new_name?: string }).new_name ?? '';
    if (body.kind === 'copy') return { ops: [{ op: 'addRow', values: { ...sheets[SHEET][0], policy: name } }], policy: name };
    if (body.kind === 'delete') return { ops: [{ op: 'deleteRows', rows: [7] }], policy: 'K2', notes: ['A contract is open now.'] };
    return { ops: sheets[SHEET].flatMap((r, row) => (r.policy === 'K0' ? [{ op: 'set' as const, row, column: 'policy', value: name }] : [])), policy: name, renamed: { from: 'K0', to: name } };
  };
  await setValue(at('Name of a policy set'), 'K2');
  await click(button(view.container, 'Copy K0'));
  await wait();
  expect(at('Policy set')?.value).toBe('K2');
  expect(settings.policy).toBe('K0');
  await click(button(view.container, 'Delete K2'));
  await wait();
  expect(text()).toContain('A contract is open now.');
  await setValue(at('Policy set'), 'K0');
  await setValue(at('Name of a policy set'), 'K9');
  await click(button(view.container, 'Rename K0'));
  await wait();
  expect(sheets[SHEET].filter((r) => r.policy === 'K9')).toHaveLength(6);
  expect(at('Policy set')?.value).toBe('K9');
  expect(settings).toEqual({ fromYear: 2030, policy: 'K9' });
  expect(text()).toContain('The run uses this set.');
});

it('names a new set before it has rows, and says so', async () => {
  await show({ ...fixture.sheets, [SHEET]: [] });
  expect(text()).toContain('There is no policy set yet: name one.');
  await setValue(at('Name of a policy set'), ' K5 ');
  await click(button(view.container, 'New set'));
  await wait();
  expect(at('Policy set')?.textContent).toContain('K5 (no rows yet)');
  await click(at('Add Base rate'));
  await type('Base rate for all', '0.02');
  expect(planned()[0]).toMatchObject({ kind: 'values', policy: 'K5', values: { base_rate: '0.02' } });
  expect(edits).toEqual([]);
});

it('plans again where the rows changed while the server worked', async () => {
  await show();
  const seen: number[] = [];
  let push: (rows: GridRow[]) => void = () => {};
  await view.unmount();
  function Held() {
    const [model, setModel] = React.useState(fixture.sheets);
    push = (rows) => setModel({ ...fixture.sheets, [SHEET]: rows });
    return <PoliciesCard model={model} settings={settings} saved={async () => undefined} onSettings={() => undefined} onEdit={async (_, ops) => { edits.push(ops); }} />;
  }
  plan = (body) => {
    const rows = (body.sheets as Record<string, GridRow[]>)[SHEET];
    seen.push(rows.length);
    if (seen.length === 1) push([{ policy: 'K0', instrument: 'x' }, ...fixture.sheets[SHEET]]);
    return { ops: [{ op: 'set', row: rows.length - 6, column: 'value', value: 1 }] };
  };
  view = await mount(<Held />);
  await wait();
  await type('Investment subsidy for pv', '1');
  await wait();
  expect(seen).toEqual([7, 8]);
  expect(edits).toEqual([[{ op: 'set', row: 2, column: 'value', value: 1 }]]);
});

it('states how a policy applies, which go together and how many a project may have', async () => {
  await show();
  expect(at('How Investment subsidy applies')?.value).toBe('chosen');
  // only what is not mandatory has a place in the order and in the table of pairs
  expect(at('Take Public grid connection later') ?? at('Take Long contract later')).toBeNull();
  await setValue(at('How Investment subsidy applies'), 'automatic');
  await type('Most policies of one project', '1');
  const pair = view.container.querySelector<HTMLElement>('[aria-label="Which policies go together"] button');
  expect(pair?.getAttribute('aria-pressed')).toBe('true');
  await click(pair);
  await click(view.container.querySelector<HTMLElement>('[aria-label="How policies apply"] [aria-label$=" later"]'));
  await wait();
  const free = answer.rules.blocks.filter((b) => b.applies !== 'mandatory').map((b) => b.block);
  expect(free).toHaveLength(2);
  expect(planned()).toEqual([
    { kind: 'rules', policy: 'K0', block: 'investment_subsidy', applies: 'automatic' },
    { kind: 'rules', policy: 'K0', max_policies: '1' },
    { kind: 'pair', policy: 'K0', first: free[0], second: free[1], together: 'no' },
    { kind: 'order', policy: 'K0', order: [free[1], free[0]] },
  ]);
  expect(text()).toContain('Only if its company chooses it and gets it');
});

it('states yearly limits, names what they still need, and edits their own sheet', async () => {
  plan = () => ({ sheet: 'RAGNAROK_SimPolicyLimits', ops: [{ op: 'set', row: 0, column: 'mw', value: 100 }] });
  await show();
  expect(text()).toContain('allocation, carry_over, budget_counts of investment_subsidy');
  await setValue(at('Allocation of Investment subsidy'), 'bids');
  await type('MW of Investment subsidy in every year', '100');
  await type('Another year of Investment subsidy', '2031');
  await click(button(view.container, 'Add Investment subsidy in a year'));
  await click(at('Remove the limit of Investment subsidy in every year'));
  await wait();
  expect(planned()).toEqual([
    { kind: 'rules', policy: 'K0', block: 'investment_subsidy', allocation: 'bids' },
    { kind: 'limit', policy: 'K0', block: 'investment_subsidy', year: null, mw: '100' },
    { kind: 'limit', policy: 'K0', block: 'investment_subsidy', year: '2031', cost: '', mw: '', mwh: '', projects: '' },
    { kind: 'limit', policy: 'K0', block: 'investment_subsidy', year: null, remove: true },
  ]);
  expect(sheets.RAGNAROK_SimPolicyLimits[0]).toMatchObject({ cost: 5e6, mw: 100 });
  expect(at('Cost (currency) of Carbon price in every year')?.disabled).toBe(true);
});

it('states what a selected project is paid, only where a bid can be paid', async () => {
  const limits = [{ year: null, cost: 5e6, mw: null, mwh: null, projects: null }];
  answer = { ...answer, rules: { ...answer.rules, blocks: answer.rules.blocks.map((b) => (b.block === 'investment_subsidy' ? { ...b, allocation: 'bids', pays: 'last_bid', bid_unit: 'currency/MW' }
    : b.block === 'carbon_price' ? { ...b, allocation: 'bids', limits } : b)) } };
  await show();
  expect(at('Payment of Investment subsidy')?.value).toBe('last_bid');
  expect(text()).toContain('Highest bid allowed (currency/MW)');
  expect(text()).toContain('A higher bid that is selected raises the price of all before it');
  await setValue(at('Payment of Investment subsidy'), 'own_bid');
  await type('Highest bid for Investment subsidy', '80000');
  expect(planned()).toEqual([
    { kind: 'rules', policy: 'K0', block: 'investment_subsidy', pays: 'own_bid' },
    { kind: 'rules', policy: 'K0', block: 'investment_subsidy', highest_bid: '80000' },
  ]);
  expect(at<HTMLSelectElement>('Payment of Carbon price')?.options).toHaveLength(1);
  expect(text()).toContain('so nobody can be paid a bid');
});

it('states a ppa by its offers, several at once', async () => {
  answer = { ...fixture.answer, offers: ['sun', 'wind'], rows: [...fixture.answer.rows, { ...fixture.answer.rows[0], row: 20, instrument: 'ppa', block: 'ppa', value: 'sun', unit: 'offer', applies_to: 'all' }] };
  await show();
  const picks = () => Array.from(at<HTMLElement>('PPA for all')?.querySelectorAll('input') ?? []);
  expect(picks().map((i) => i.checked)).toEqual([true, false]);
  await click(picks()[1]);
  await wait();
  expect(planned()).toMatchObject([{ kind: 'values', applies_to: 'all', values: { ppa: 'sun, wind' }, units: { ppa: 'offer' } }]);
});

it('shows the combinations a project may choose', async () => {
  await show();
  await setValue(at('Project that chooses'), 'pv2');
  await click(button(view.container, 'Show the combinations'));
  await wait();
  const asked = calls.find((c) => c.url.endsWith('/options'));
  expect(asked?.body).toMatchObject({ project: 'pv2', policy: 'K0', year: 2030, actor: 'Sun' });
  expect(at('Combinations')?.textContent).toContain('Investment subsidy + Carbon price45.55010012,34510,390-60 %');
  expect(at('Combinations')?.textContent).toContain('Needs a bid for Investment subsidy. At a bid of 57,610.5 currency/MW the equity earns just its required return, and at most 90,000 is allowed; 0.84 currency/MW more on the day of the decision for each currency/MW above it at first, then by the points in policy_bid_points. Paid its own bid, not the stated value');
  expect(at('Combinations')?.textContent).toContain('Not possible: guarantee is missing. Only once refused: Carbon price');
  expect(at('Combinations')?.textContent).toContain('PPA with Factory for 50 MW and 219,000 MWh a year at 83 currency/MWh, if no other project of the year takes the buyer. Certificates counted at 7 each');
});

it('compares the set that is shown with another one', async () => {
  await show();
  await setValue(at('Compare with'), 'K1');
  await click(button(view.container, 'Compare K0'));
  await wait();
  expect(calls.find((c) => c.url.endsWith('/compare'))?.body).toMatchObject({ year: 2030, actor: null, against: 'K1', policies: ['K0'] });
});
