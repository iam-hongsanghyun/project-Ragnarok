/** The cards that functions offer to the dashboard fit together: saved dashboards hold their kinds, and their places state one order. */
import { expect, it } from '@jest/globals';
import type { RunResults } from 'app/types';
import { buildResultPreset } from 'results/results/analytics/logic/dashboard/resultPreset';
import { resultCards, type ResultLayout } from './resultCards';

const kinds = (results: unknown) => buildResultPreset(results as RunResults).cards.map((c) => c.kind);

it('has each kind once, and one place for each in a layout', () => {
  const cards = resultCards();
  expect(cards.length).toBeGreaterThan(50);
  expect(new Set(cards.map((c) => c.kind)).size).toBe(cards.length);
  for (const layout of ['run', 'market'] as ResultLayout[]) {
    const orders = cards.flatMap((c) => c.places?.[layout]?.order ?? []);
    expect([layout, new Set(orders).size]).toEqual([layout, orders.length]);
  }
});

it('shows a card where the run has its result, between the charts of the dashboard', () => {
  expect(kinds({ dayAhead: {}, pollutants: {} })).toEqual([
    'kpi-strip', 'chart', 'chart', 'chart', 'pivot', 'pivot', 'chart', 'chart', 'duration-curve', 'duration-curve', 'merit-order', 'chart',
    'pollutants', 'day-ahead', 'carrier-analysis', 'notes',
  ]);
  expect(kinds({ powerFlow: {} })).toEqual(['kpi-strip', 'power-flow', 'map', 'notes']);
  expect(kinds({ marketSimulation: {} })).toEqual(['kpi-strip', 'chart', 'chart', 'merit-order', 'market-simulation', 'auction-book', 'notes']);
});
