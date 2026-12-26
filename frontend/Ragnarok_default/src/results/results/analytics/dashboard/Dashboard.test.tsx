/** Row heights of the results dashboard. */
import React, { act } from 'react';
import { createRoot } from 'react-dom/client';
import { describe, expect, it } from '@jest/globals';
import { Dashboard } from './Dashboard';
import type { Card } from '../logic/dashboard/types';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
(globalThis as { ResizeObserver?: unknown }).ResizeObserver = class { observe() {} disconnect() {} };

const cards = [{ id: 'k', kind: 'kpi-strip' }, { id: 'n', kind: 'notes' }] as Card[];
const row = (id: string, cardIds: string[]) => ({
  id, height: 90, autoHeight: false, cells: cardIds.map((cardId, i) => ({ id: `${id}${i}`, flex: 1, cardId })),
});

describe('Dashboard', () => {
  it('lets a row of KPI tiles grow with them, and keeps the height of other rows', async () => {
    const layout = { cards, rows: [row('a', ['k']), row('b', ['n']), row('c', ['k', 'n'])] };
    const box = document.createElement('div');
    const root = createRoot(box);
    await act(async () => root.render(
      <Dashboard layout={layout} onLayoutChange={() => undefined} editing={false} renderCard={() => null} cardTitle={(c) => c.kind} />,
    ));
    const sizes = Array.from(box.querySelectorAll<HTMLElement>('.db-row')).map((el) => [el.style.height, el.style.minHeight]);
    expect(sizes).toEqual([['', '90px'], ['90px', ''], ['90px', '']]);
    act(() => root.unmount());
  });
});
