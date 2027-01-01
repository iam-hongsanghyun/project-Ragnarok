/** The price loop: what is sent, each pass as it is found, and an end that is not settled said as such. No solve. */
import React from 'react';
import { afterEach, beforeEach, describe, expect, it } from '@jest/globals';
import { button, click, mount, settle, setValue, stubFetch, type Mounted } from 'app/testing/dom';
import { draftOf, offerFields, setOffer } from './logic/tables';
import { PriceLoopSection } from './sections/PriceLoop';

let mounted: Mounted | null = null;
beforeEach(() => { localStorage.clear(); });
afterEach(async () => { await mounted?.unmount(); mounted = null; });
const none = { state: 'none', message: '', inputs: { tolerance: null, maxIterations: null, damping: null }, targets: [], passes: [], end: null, notes: [] };
const site = (loadMwh: number, meanPrice: number, answerMwh: number, priceChange: number | null, cost: number) => ({
  site: 'Plant', bus: 'g', meanPrice, loadMwh, drawMwh: answerMwh, outsideMwh: 0, answerMwh, priceChange, drawChange: 1, change: priceChange === null ? null : 1, cost,
});
const ended = {
  state: 'not settled', message: 'Not converged after 2 pass(es).', inputs: { tolerance: 0.01, maxIterations: 2, damping: null }, targets: ['procurement-loop-site'],
  passes: [{ pass: 1, gridRun: 'a', siteRun: 'b', start: true, error: null, cost: 540, change: null, sites: [site(12, 60, 0, null, 540)] }, { pass: 2, gridRun: 'c', siteRun: 'd', start: false, error: null, cost: 360, change: 1, sites: [site(0, 30, 12, 0.5, 360)] }],
  end: {
    siteRun: 'd', cost: 360, firstCost: 540, costChange: -180, sites: [{ site: 'Plant', bus: 'g', meanPrice: 30, firstMeanPrice: 60, meanPriceChange: -30, drawMwh: 12, firstDrawMwh: 0, cost: 360, firstCost: 540 }],
    plan: [{ site: 'Plant', total: 360, offers: [{ offer: 'spot', mw: 12, energyMwh: 12 }, { offer: 'dear', mw: 0, energyMwh: 0 }], equipment: [] }],
  },
  notes: ['It is no proof that only one such point exists.'],
};

describe('the page Price loop', () => {
  it('sends the rule, runs the loop in Flow and shows every pass and how it ended', async () => {
    let ran = false;
    const calls = stubFetch((url) => {
      if (url.endsWith('/api/flow/run')) { ran = true; return { json: {} }; }
      return { json: ran ? ended : none };
    });
    const went: string[] = [];
    mounted = await mount(<PriceLoopSection currencySymbol="$" onNavigate={(s) => went.push(s)} />);
    await settle();
    const field = (label: string) => mounted!.container.querySelector<HTMLInputElement>(`[aria-label="${label}"]`);
    await setValue(field('Tolerance (0.01 = 1 %)'), '0.01');
    await setValue(field('Most passes'), '2');
    await click(button(mounted.container, 'Start'));
    await settle();
    expect(calls.find((c) => c.url.endsWith('/procurement/loop'))!.body).toMatchObject({ tolerance: 0.01, maxIterations: 2, damping: null });
    const rows = Array.from(mounted.container.querySelectorAll('[data-table="loop-passes"] tr')).map((r) => Array.from(r.children).map((c) => c.textContent).join('|'));
    expect(rows.slice(1)).toEqual(['1, present load|12|60|0|540|-|100 %', '2|0|30|12|360|50 %|100 %']);
    const said = mounted.container.textContent ?? '';
    expect(said).toContain('Not settled. Not converged after 2 pass(es).');
    expect(said).toContain('cost 360 $, -180 against the plan at the first price');
    expect(said).toContain('signed spot 12 MW (12 MWh).');
    expect(said).toContain('no proof');
    await click(button(mounted.container, 'Show in Flow'));
    expect(went).toEqual(['Flow']);
  });

  it('keeps three answers to where the energy of an offer is made', () => {
    expect(draftOf([{ offer: 'A', in_grid: false }, { offer: 'B', in_grid: 'yes' }, { offer: 'C' }])).toEqual([{ offer: 'A', in_grid: 'no' }, { offer: 'B', in_grid: 'yes' }, { offer: 'C' }]);
    expect(offerFields({ kind: 'delivered' }).volume.map((f) => f.key)).toContain('in_grid');
    expect(offerFields({ kind: 'delivered', energy: 'gas' }).volume.map((f) => f.key)).not.toContain('in_grid');
    expect(setOffer({ kind: 'delivered', in_grid: 'no' }, 'kind', 'settled')).toEqual({ kind: 'settled' });
  });
});
