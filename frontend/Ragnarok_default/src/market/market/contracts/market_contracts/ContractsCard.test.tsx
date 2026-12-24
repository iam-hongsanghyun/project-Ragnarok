/** ContractsCard with answers of the server (contracts.fixture.json, kept up to date by backend/tests/market/test_market_contract_sheets.py): every edit is planned there and goes through `onEdit`. */
import React, { act } from 'react';
import { readFileSync } from 'fs';
import { resolve } from 'path';
import { afterEach, beforeEach, expect, it } from '@jest/globals';
import { applyOps } from 'model/editor/sheetOps';
import type { GridRow } from 'app/types';
import { button, click, mount, setValue, settle, stubFetch, type Mounted } from 'app/testing/dom';
import type { Contracts, Partners, Plan } from './api';
import { ContractsCard } from './ContractsCard';

const fixture = JSON.parse(readFileSync(resolve(process.cwd(), 'src/market/market/contracts/market_contracts/contracts.fixture.json'), 'utf-8')) as {
  sheets: Record<string, GridRow[]>; answer: Contracts; partners: Partners;
};

let view: Mounted;
let sheets: Record<string, GridRow[]>;
let partners: Partners | string;
let saves: number;
let plan: (body: Record<string, unknown>) => Partial<Plan> | string;
let calls: ReturnType<typeof stubFetch>;
beforeEach(() => { localStorage.clear(); partners = fixture.partners; saves = 0; plan = () => ({}); });
afterEach(async () => { await view.unmount(); });

const wait = async () => { for (let i = 0; i < 5; i += 1) await settle(); };
const show = async (settings: { fromYear?: number; policy?: string } = { fromYear: 2030, policy: 'K0' }) => {
  sheets = fixture.sheets;
  calls = stubFetch((url, body) => {
    if (url.endsWith('/partners')) return typeof partners === 'string' ? { status: 422, json: { detail: partners } } : { json: partners };
    if (!url.endsWith('/plan')) return { json: fixture.answer };
    const made = plan(body);
    return typeof made === 'string' ? { status: 422, json: { detail: made } } : { json: { sheet: 'RAGNAROK_SimContracts', ops: [], notes: [], ...made } };
  });
  function Held() {
    const [model, setModel] = React.useState(fixture.sheets);
    return (
      <ContractsCard
        model={model} settings={settings} saved={async () => { saves += 1; }}
        onEdit={async (sheet, ops) => { sheets = { ...sheets, [sheet]: applyOps(sheets[sheet] ?? [], ops) }; setModel(sheets); }}
      />
    );
  }
  view = await mount(<Held />);
  await wait();
};
const at = <T extends HTMLElement = HTMLInputElement>(label: string) => view.container.querySelector<T>(`[aria-label="${label}"]`);
const text = () => view.container.textContent ?? '';
const planned = () => calls.filter((c) => c.url.endsWith('/plan')).map((c) => ({ kind: c.body.kind, choice: c.body.choice }));
const type = async (label: string, value: string) => {
  await setValue(at(label), value);
  await act(async () => { at(label)?.dispatchEvent(new FocusEvent('focusout', { bubbles: true })); });
  await wait();
};

it('shows the sheets with what is wrong in a row, the rules they need and what stops a run', async () => {
  await show();
  for (const s of fixture.answer.sheets) expect(text()).toContain(s.title);
  expect(text()).toContain('settlement is blank (take_or_pay is settled over a period): hour, month, year');
  expect(text()).toContain('no row named certificate_price_rule');
  expect(at('Rules for contracts')?.textContent).toContain('ppa_price_rulemiddle');
  expect(calls[0].body).toMatchObject({ year: 2030, sheets: { generators: [{ name: 'sun', carrier: 'solar' }] } });
});

it('opens a row: terms of a ppa only for a ppa, choices from the project, and a refusal at its cell', async () => {
  plan = (body) => ((body.choice as { values: Record<string, unknown> }).values.take_or_pay ? 'take_or_pay: 2 must be 0 or more and 1 or less' : { ops: [{ op: 'set', row: 1, column: 'settlement', value: 'month' }] });
  await show();
  await click(at('Edit row 1 of Contracts'));
  expect(at('Take-or-pay share: row 1 of Contracts')).toBeNull();
  await click(at('Edit row 2 of Contracts'));
  expect(Array.from(at('On-site at: row 2 of Contracts')?.querySelectorAll('option') ?? []).map((o) => o.value)).toEqual(['', 'works', 'office']);
  await setValue(at('Settlement period: row 2 of Contracts'), 'month');
  await wait();
  expect(planned()).toEqual([{ kind: 'state', choice: { sheet: 'contracts', row: 2, values: { settlement: 'month' } } }]);
  expect(sheets.RAGNAROK_SimContracts[1]).toEqual({ ...fixture.sheets.RAGNAROK_SimContracts[1], settlement: 'month' });
  expect(sheets.RAGNAROK_SimContracts[0]).toBe(fixture.sheets.RAGNAROK_SimContracts[0]);
  await type('Take-or-pay share: row 2 of Contracts', '2');
  expect(text()).toContain('2 must be 0 or more and 1 or less');
});

it('adds a row by its key and removes one', async () => {
  plan = (body) => (body.kind === 'remove' ? { ops: [{ op: 'deleteRows', rows: [1] }], notes: ['RAGNAROK_SimTariffs, row 1 still names the contract old'] }
    : { sheet: 'RAGNAROK_SimTariffs', ops: [{ op: 'addRow', values: { contract: 't', hours: '0-8' } }], notes: ['Row 1: price is blank'] });
  await show();
  await setValue(at('New Contract: Contracts'), 'old');
  await click(at('Add to Contracts'));
  expect(text()).toContain('Row 2 is this one');
  await setValue(at('New Contract: Tariffs by hour'), 't');
  await setValue(at('New Hours: Tariffs by hour'), '0-8');
  await click(at('Add to Tariffs by hour'));
  await wait();
  expect(sheets.RAGNAROK_SimTariffs).toEqual([{ contract: 't', hours: '0-8' }]);
  await click(at('Remove row 2 of Contracts'));
  await wait();
  expect(planned()).toEqual([{ kind: 'state', choice: { sheet: 'tariffs', values: { contract: 't', hours: '0-8' } } }, { kind: 'remove', choice: { sheet: 'contracts', row: 2 } }]);
  expect(sheets.RAGNAROK_SimContracts).toHaveLength(1);
  expect(text()).toContain('still names the contract old');
});

it('does not touch a row that is no longer the one shown', async () => {
  plan = () => ({ ops: [{ op: 'deleteRows', rows: [0] }] });
  await show();
  await click(at('Remove row 1 of Contracts'));
  await wait();
  await click(at('Remove row 2 of Contracts')); // the answer still shows two rows, the sheet has one
  await wait();
  expect(planned()).toHaveLength(1);
  expect(text()).toContain('The rows changed in the meantime');
});

it('finds partners on saved sheets and adds the contracts that are signed', async () => {
  plan = (body) => ({ ops: [{ op: 'addRow', values: (body.choice as { contracts: GridRow[] }).contracts[0] }] });
  await show();
  await click(button(view.container, 'Find partners in 2030'));
  await wait();
  expect(saves).toBe(1);
  expect(calls.find((c) => c.url.endsWith('/partners'))?.body).toMatchObject({ year: 2030, policy: 'K0' });
  expect(at('Pairs')?.textContent).toContain('opvSunFactory50219,0005095yes');
  await click(button(view.container, 'Add 1 contract(s)'));
  await wait();
  expect(sheets.RAGNAROK_SimContracts[2]).toEqual(fixture.partners.signed[0].contract);
  expect(text()).toContain('1 contract(s) were added');
});

it('says why nobody signs, and needs a year', async () => {
  partners = { ...fixture.partners, signed: [], why_none: 'RAGNAROK_SimMarket: no row named ppa_price_rule', pairs: [{ ...fixture.partners.pairs[0], fits: false }] };
  await show();
  await click(button(view.container, 'Find partners in 2030'));
  await wait();
  expect(text()).toContain('no row named ppa_price_rule');
  expect(text()).toContain('no: the lowest price is above the highest');
  await view.unmount();
  await show({});
  expect(button(view.container, 'Find partners')?.disabled).toBe(true);
});
