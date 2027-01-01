/**
 * The chart card and `GET /api/runs/{name}/metrics?start=&timeframe=` give the same numbers.
 *
 * Both sides reduce the rows of `backend/tests/fixtures/metric_window_parity.json` (the server side is
 * `backend/tests/results/test_metric_window.py`).
 */
import fs from 'fs';
import path from 'path';
import { describe, expect, test } from '@jest/globals';
import type { MetricOption, TimeframeOption, TimeSeriesRow, TimeSeriesSeries } from 'app/types';
import { aggregateMetricRows } from 'app/runs/logic/analytics';

interface Fixture {
  rows: TimeSeriesRow[];
  series: TimeSeriesSeries[];
  hours: number[];
  cases: Array<{ timeframe: TimeframeOption; reducer: MetricOption['reducer']; start: number; end: number; rows: TimeSeriesRow[] }>;
}

const fixturePath = path.resolve(process.cwd(), '../../backend/tests/fixtures/metric_window_parity.json');
const fixture: Fixture = JSON.parse(fs.readFileSync(fixturePath, 'utf8'));

describe('metric window: the card equals the server', () => {
  test.each(fixture.cases.map((c) => [`${c.timeframe} ${c.reducer} ${c.start}-${c.end}`, c] as const))('%s', (_name, c) => {
    const metric = { rows: fixture.rows, series: fixture.series, reducer: c.reducer } as MetricOption;
    expect(aggregateMetricRows(metric, c.start, c.end - 1, c.timeframe, fixture.hours)).toEqual(c.rows);
  });
});
