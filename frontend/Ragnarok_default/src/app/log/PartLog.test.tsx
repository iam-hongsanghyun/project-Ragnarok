/** The log of a part shows its own entries, takes one out or goes back, and reloads the model afterwards. */
import React from 'react';
import { afterEach, describe, expect, it, jest } from '@jest/globals';
import { button, click, mount, settle, stubFetch, type Mounted } from 'app/testing/dom';
import { AdjustQueryPanel } from 'tools/forge/AdjustQueryPanel';
import { AppliedDemand } from 'tools/forge/AppliedDemand';
import { PartLog } from './PartLog';

const entry = (id: number, text: string, more = {}) => ({
  id, function: 'generation', kind: 'multiply', sheet: 'generators', column: 'p_nom', text, time: '2030-01-01T00:00:00+00:00', actor: 'user', source: 'Forge',
  series: false, cells: [{ name: 'gas', original: 10, value: 20 }], typed: [], gone: [], typedHours: {}, earlier: {}, ...more,
});
const ENTRIES = [entry(1, 'p_nom of generators x 2', { typed: ['coal'], earlier: { coal: 50 } }), entry(3, 'p_nom of generators +5')];
const TYPED = [{ function: 'generation', sheet: 'generators', column: 'p_nom', name: 'coal', series: false, hours: 1, original: 50, value: 70 }];
const idle = async () => {};

const fetchBefore = globalThis.fetch;
let mounted: Mounted | null = null;
afterEach(async () => { await mounted?.unmount(); mounted = null; globalThis.fetch = fetchBefore; window.localStorage.clear(); });
const show = async (element: React.ReactElement) => { mounted = await mount(element); await settle(); await settle(); return mounted.container; };

describe('the log of a part', () => {
  it.each([
    ['Go back to here', '/back', { function: 'generation', entry: 1 }],
    ['Back to original', '/back', { function: 'generation', entry: null }],
    ['Remove', '/remove', { function: 'generation', entry: 1 }],
    ['Take back', '/typed/remove', { function: 'generation', sheet: 'generators', column: 'p_nom', name: 'coal' }],
  ])('%s', async (label, path, body) => {
    const calls = stubFetch((_url, sent) => ({ json: Object.keys(sent).length ? { removed: [], changed: 1, entries: [], typed: [] } : { entries: ENTRIES, typed: TYPED } }));
    const reload = jest.fn(idle);
    const root = await show(<PartLog part="generation" title="Applied to generation" onSessionSync={idle} onSessionReload={reload} />);
    expect(new URL(calls[0].url, 'http://x').searchParams.get('function')).toBe('generation');
    expect(Array.from(root.querySelectorAll('tbody strong')).map((n) => n.textContent)).toEqual(ENTRIES.map((e) => e.text));
    expect(root.textContent).toContain('coal (original before: 50)');
    await click(button(root, label));
    await settle();
    expect(calls[1].url).toContain(`/api/function-log${path}`);
    expect(calls[1].body).toMatchObject(body);
    expect(reload).toHaveBeenCalledTimes(1);
    expect(root.textContent).toContain('Nothing is applied');
  });

  it('is shown by the Forge for the attribute that is about to change', async () => {
    window.localStorage.setItem('ui:forge-adjust-query', JSON.stringify({
      target: 'generators', attribute: 'p_nom', temporalPref: false, filters: [], op: 'multiply', amount: '400', unit: 'mw', scope: 'each', split: 'proportional',
      derive: { source_attr: '', coefficient: 1, constant: 0 },
    }));
    const calls = stubFetch(() => ({ json: { entries: ENTRIES, typed: [] } }));
    const onApply = jest.fn(async () => ({ matched: 1, temporal: false, sheet: 'generators', changed: 1 }));
    const root = await show(<AdjustQueryPanel model={{ generators: [{ name: 'gas' }] } as never} sheetsWithRows={['generators']} onPreview={jest.fn() as never} onApply={onApply} onStatus={idle} />);
    expect(Object.fromEntries(new URL(calls[0].url, 'http://x').searchParams)).toMatchObject({ sheet: 'generators', column: 'p_nom' });
    expect(root.textContent).toContain('p_nom of generators x 2');
    await click(button(root, 'Apply'));
    expect(onApply).toHaveBeenCalledWith(expect.objectContaining({ mode: 'replace', edit: { op: 'multiply', amount: 4 } }));
  });

  it('has no button for an entry that follows the demand', async () => {
    stubFetch(() => ({ json: { entries: [entry(2, 'p_nom of links with the peak of their load', { automatic: true })], typed: [] } }));
    const root = await show(<PartLog part="demand" title="Applied to demand" onSessionSync={idle} onSessionReload={idle} />);
    expect(root.textContent).toContain('Follows the demand');
    expect(root.querySelector('[aria-label="Remove entry 2"]')).toBeNull();
  });

  it('is shown by the forecast, which replaces what is applied or goes on from it', async () => {
    stubFetch(() => ({ json: { entries: [entry(1, 'loads-p_set of loads forecast 2030 to 2032, x 1.21', { kind: 'forecast' }), entry(2, 'another', { kind: 'ev_load' })], typed: [] } }));
    const onMode = jest.fn();
    const root = await show(<AppliedDemand model={{}} kind="forecast" mode="replace" onMode={onMode} />);
    expect(root.textContent).toContain('forecast 2030 to 2032');
    expect(root.textContent).not.toContain('another');
    await click(button(root, 'Apply on top of it'));
    expect(onMode).toHaveBeenCalledWith('add');
  });
});
