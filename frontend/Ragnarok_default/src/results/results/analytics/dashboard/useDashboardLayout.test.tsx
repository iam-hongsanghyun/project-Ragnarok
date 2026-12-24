/** The Result tab shows the cards of the opened run, and keeps a layout that the person changed. */
import React, { act } from 'react';
import { beforeEach, expect, it, jest } from '@jest/globals';
import { mount } from 'app/testing/dom';
import type { DashboardLayout } from 'results/results/analytics/logic/dashboard/types';
import { cardKinds, useDashboardLayout } from './useDashboardLayout';

const KEY = 'ragnarok:dashboard:result';
let made = 0;
const layoutOf = (...kinds: string[]): DashboardLayout => {
  made += 1;
  const cards = kinds.map((kind) => ({ id: `${kind}-${made}`, kind }));
  return { cards, rows: cards.map((c) => ({ id: `row-${c.id}`, height: 100, cells: [{ id: `cell-${c.id}`, flex: 1, cardId: c.id }] })) } as never;
};
let hook: ReturnType<typeof useDashboardLayout>;
/** Open a run whose default layout has `kinds`, do `then`, and close it. Returns the kinds that were shown first. */
async function open(kinds: string[], then?: () => void): Promise<string[]> {
  const preset = layoutOf(...kinds);
  function Probe() { hook = useDashboardLayout(preset, KEY, true); return null; }
  const mounted = await mount(<Probe />);
  const shown = hook.layout.rows.map((r) => hook.layout.cards.find((c) => c.id === r.cells[0].cardId)!.kind as string);
  if (then) await act(async () => then());
  await act(async () => { jest.advanceTimersByTime(500); });
  await mounted.unmount();
  return shown;
}

beforeEach(() => { window.localStorage.clear(); jest.useFakeTimers(); });

it('shows the layout of the opened run while nobody changed it', async () => {
  await open(['kpi-strip', 'reserve', 'notes']);
  expect(await open(['kpi-strip', 'day-ahead', 'notes'])).toEqual(['kpi-strip', 'day-ahead', 'notes']);
});

it('keeps a changed layout, adds what is new and leaves out what was taken out', async () => {
  await open(['kpi-strip', 'reserve', 'notes'], () => {
    const cards = hook.layout.cards.filter((c) => c.kind !== 'reserve');
    hook.setLayout({ cards, rows: hook.layout.rows.filter((r) => cards.some((c) => c.id === r.cells[0].cardId)) });
  });
  expect(await open(['kpi-strip', 'reserve', 'day-ahead', 'notes'])).toEqual(['kpi-strip', 'day-ahead', 'notes']);
  expect(await open(['kpi-strip', 'reserve', 'notes'])).toEqual(['kpi-strip', 'day-ahead', 'notes']);
});

it('adds the new cards to a layout saved before changes were recorded', async () => {
  window.localStorage.setItem(KEY, JSON.stringify({ active: layoutOf('kpi-strip', 'notes'), saved: [] }));
  expect(await open(['kpi-strip', 'flex-demand', 'notes'])).toEqual(['kpi-strip', 'flex-demand', 'notes']);
});

it('follows the run again after a reset', async () => {
  await open(['kpi-strip', 'notes'], () => hook.setLayout(layoutOf('notes')));
  await open(['kpi-strip', 'notes'], () => hook.resetToDefault());
  expect(await open(['kpi-strip', 'reserve'])).toEqual(['kpi-strip', 'reserve']);
  expect(cardKinds(layoutOf('notes', 'notes'))).toEqual(['notes']);
});
