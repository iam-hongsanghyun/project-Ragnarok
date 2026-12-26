/** The cards of grid finance, tariffs and refunds with an answer of the server (tariffs.fixture.json, kept up to date by backend/tests/market/test_market_tariff_sheets.py). */
import React from 'react';
import { readFileSync } from 'fs';
import { resolve } from 'path';
import { afterEach, beforeEach, expect, it } from '@jest/globals';
import { applyOps } from 'model/editor/sheetOps';
import type { GridRow } from 'app/types';
import { click, mount, setValue, settle, stubFetch, type Mounted } from 'app/testing/dom';
import type { MarketRunDetail } from 'market/structure/stages/market_clock/api';
import type { FormulaRegistry } from 'market/market/companies/project_finance/api';
import type { Tariffs } from './api';
import { GridResultsCard, TariffResultsCard } from './TariffResultsCard';
import { GridFinanceCard, TariffsCard } from './TariffsCard';

const fixture = JSON.parse(readFileSync(resolve(process.cwd(), 'src/market/market/contracts/market_tariffs/tariffs.fixture.json'), 'utf-8')) as {
  sheets: Record<string, GridRow[]>; answer: Tariffs; formulas: FormulaRegistry;
};

let view: Mounted;
let calls: ReturnType<typeof stubFetch>;
beforeEach(() => { localStorage.clear(); });
afterEach(async () => { await view.unmount(); });

const wait = async () => { for (let i = 0; i < 5; i += 1) await settle(); };
const text = () => view.container.textContent ?? '';
const at = <T extends HTMLElement = HTMLInputElement>(label: string) => view.container.querySelector<T>(`[aria-label="${label}"]`);

it('shows tariffs and refunds on one card and the grid on the other, with what is wrong in a row, and edits a row by the plan of the server', async () => {
  let sheets = fixture.sheets;
  calls = stubFetch((url) => {
    if (url.endsWith('/formulas')) return { json: fixture.formulas };
    if (url.endsWith('/plan')) return { json: { sheet: 'RAGNAROK_SimRefunds', ops: [{ op: 'set', row: 0, column: 'pay', value: 'next_year' }], notes: [] } };
    return { json: fixture.answer };
  });
  function Held() {
    const [model, setModel] = React.useState(fixture.sheets);
    const props = { model, settings: { fromYear: 2030, policy: 'K7' }, onEdit: async (sheet: string, ops: Parameters<typeof applyOps>[1]) => { sheets = { ...sheets, [sheet]: applyOps(sheets[sheet] ?? [], ops) }; setModel(sheets); } };
    return <><div id="grid"><GridFinanceCard {...props} /></div><div id="tariffs"><TariffsCard {...props} /></div></>;
  }
  view = await mount(<Held />);
  await wait();
  expect(calls.find((c) => c.url.endsWith('/market/tariffs'))?.body).toMatchObject({ year: 2030, policy: 'K7', sheets: { RAGNAROK_SimGridFinance: fixture.sheets.RAGNAROK_SimGridFinance } });
  for (const s of fixture.answer.sheets) expect(text()).toContain(s.title);
  const parts = (id: string) => Array.from(view.container.querySelectorAll(`#${id} section`)).map((s) => s.getAttribute('aria-label'));
  expect(parts('grid')).toEqual(['Grid finance']);
  expect(parts('tariffs')).toEqual(['Tariffs that follow cost', 'Refunds to consumers']);
  expect(text()).toContain(fixture.answer.sheets.find((s) => s.id === 'refunds')?.rows[0].wrong[0]);
  await click(at('Edit row 1 of Refunds'));
  await setValue(at('Paid: row 1 of Refunds'), 'next_year');
  await wait();
  expect(calls.filter((c) => c.url.endsWith('/plan')).map((c) => c.body.choice)).toEqual([{ sheet: 'refunds', row: 1, values: { pay: 'next_year' } }]);
  expect(sheets.RAGNAROK_SimRefunds[0]).toEqual({ ...fixture.sheets.RAGNAROK_SimRefunds[0], pay: 'next_year' });
});

const detail = {} as MarketRunDetail;

it('shows what a run found by year, and only the tables that have rows', async () => {
  stubFetch(() => ({ json: { tables: {
    state_grid_years: [{ year: 2031, actor: 'Grid', recovery: 576.19, operation: 400, cost: 976.19, debt: 1000 }],
    state_tariff_years: [{ year: 2030, seller: 'Retail', cost: 36000, income: 28800, deficit: 7200 }],
    state_refunds: [],
  } } }));
  view = await mount(<><GridResultsCard run="r1" done={3} detail={detail} /><TariffResultsCard run="r1" done={3} detail={detail} /></>);
  await wait();
  expect(at('Cost of the grid by year (currency)')?.textContent).toContain('2031Grid576.19400976.19');
  expect(at('Cost and income of the tariffs (currency)')?.textContent).toContain('7200');
  expect(at('Refunds')).toBeNull();
});

it('says why there is nothing', async () => {
  stubFetch(() => ({ json: { tables: {} } }));
  view = await mount(<TariffResultsCard run="r1" done={1} detail={detail} />);
  await wait();
  expect(text()).toContain('Nothing yet');
});
