/** The one log page: every part at first, one part by the filter, the edits, and one sync for all of them. */
import React from 'react';
import { afterEach, describe, expect, it, jest } from '@jest/globals';
import { button, click, mount, settle, stubFetch, type Mounted } from 'app/testing/dom';
import { ToastProvider } from 'app/components/Toast';
import { LOG_PARTS } from 'app/log/parts';
import { LogPage } from './LogPage';

const ENTRY = {
  id: 1, function: 'generation', kind: 'multiply', sheet: 'generators', column: 'p_nom', text: 'p_nom of generators x 2', time: '2030-01-01T00:00:00+00:00', actor: 'user',
  source: 'Forge', series: false, cells: [], typed: [], gone: [], typedHours: {}, earlier: {},
};
const fetchBefore = globalThis.fetch;
let mounted: Mounted | null = null;
afterEach(async () => { await mounted?.unmount(); mounted = null; globalThis.fetch = fetchBefore; window.localStorage.clear(); });

async function show() {
  const calls = stubFetch((url, sent) => ({
    json: url.includes('/tree') ? { parts: [{ id: asked(url), label: '', here: 0, branches: [], points: [] }] } : url.includes('/journal') ? { version: 0, entries: [] }
      : { entries: !Object.keys(sent).length && url.includes('function=generation') ? [ENTRY] : [], typed: [], removed: [], changed: 0 },
  }));
  const sync = jest.fn(async () => {});
  const reload = jest.fn(async () => {});
  mounted = await mount(<ToastProvider><LogPage onSessionSync={sync} onSessionReload={reload} /></ToastProvider>);
  await settle(); await settle();
  const root = mounted.container;
  return { root, calls, sync, reload, parts: () => Array.from(root.querySelectorAll('[data-part]')).map((n) => n.getAttribute('data-part')) };
}
const asked = (url: string): string | null => new URL(url, 'http://x').searchParams.get('function');

const of = (calls: { url: string }[], tree: boolean) => calls.filter((c) => c.url.includes('/tree') === tree).map((c) => asked(c.url)).filter(Boolean).sort();

describe('File, Log', () => {
  it('shows the log of every part and the edits, after one sync of the model', async () => {
    const { root, calls, sync, parts } = await show();
    expect(parts()).toEqual(LOG_PARTS.map((p) => p.id));
    expect(of(calls, false)).toEqual(LOG_PARTS.map((p) => p.id).sort());
    expect(of(calls, true)).toEqual(of(calls, false));
    expect(sync).toHaveBeenCalledTimes(1);
    expect(root.textContent).toContain('p_nom of generators x 2');
    expect(root.textContent).toContain('No edits recorded yet.');
  });

  it('shows one part, or the edits alone, and keeps the choice in the project', async () => {
    const { root, parts } = await show();
    await click(button(root, 'Policy'));
    expect(parts()).toEqual(['policy']);
    expect(root.textContent).not.toContain('No edits recorded yet.');
    expect(window.localStorage.getItem('ui:log:part')).toBe('"policy"');
    await click(button(root, 'Edits'));
    await settle();
    expect(parts()).toEqual([]);
    expect(root.textContent).toContain('No edits recorded yet.');
  });

  it('opens on the part a saved project names, and on every part for an unknown one', async () => {
    window.localStorage.setItem('ui:log:part', '"storage"');
    expect((await show()).parts()).toEqual(['storage']);
    await mounted!.unmount();
    window.localStorage.setItem('ui:log:part', '"nowhere"');
    expect((await show()).parts()).toHaveLength(LOG_PARTS.length);
  });

  it('reads every log again after an entry was taken out', async () => {
    const { root, calls, reload } = await show();
    const before = calls.length;
    await click(button(root, 'Remove'));
    await settle(); await settle();
    expect(reload).toHaveBeenCalledTimes(1);
    expect(of(calls.slice(before), false)).toHaveLength(LOG_PARTS.length);
    expect(of(calls.slice(before), true)).toHaveLength(LOG_PARTS.length);
    expect(calls.slice(before).filter((c) => c.url.includes('/journal'))).toHaveLength(1);
  });
});
