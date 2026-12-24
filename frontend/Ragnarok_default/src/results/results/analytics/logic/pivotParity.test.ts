/**
 * The pivot card and `POST /api/runs/{name}/pivot` give the same numbers.
 *
 * Both sides compute the cards of `backend/tests/fixtures/pivot_parity.json` over its one small run (the server
 * side is `backend/tests/results/test_run_pivot.py`). A change of the maths on one side fails here or there.
 */
import fs from 'fs';
import path from 'path';
import { beforeAll, describe, expect, test } from '@jest/globals';
import type { RunResults, WorkbookModel } from 'app/types';
import { applyConfigBundle, PypsaComponentSchema } from 'app/constants/pypsa_schema';
import { PivotChartConfig } from 'results/results/analytics/logic/dashboard/types';
import {
  buildPivotCategoryMulti,
  buildPivotDailyProfile,
  buildPivotDurationCurve,
  buildPivotMix,
  buildPivotScatter,
  buildPivotSeriesMulti,
} from './pivot';

type Table = Record<string, unknown>;

interface Fixture {
  component: PypsaComponentSchema;
  model: WorkbookModel;
  results: RunResults;
  cases: Array<{ name: string; config: PivotChartConfig; expected: Table }>;
}

const fixturePath = path.resolve(process.cwd(), '../../backend/tests/fixtures/pivot_parity.json');
const fixture: Fixture = JSON.parse(fs.readFileSync(fixturePath, 'utf8'));

beforeAll(() => {
  applyConfigBundle({ meta: {}, components: { generators: fixture.component } }, { fields: [] });
});

/** The builder `PivotChartCard` draws each chart type with. */
function card(config: PivotChartConfig): Table {
  const { model, results } = fixture;
  const attrs = config.valueAttributes ?? [config.valueAttribute];
  const weight = results.runMeta?.snapshotWeight;
  if (config.chartType === 'donut') {
    const { data, ...rest } = buildPivotMix(config, results, model, weight);
    return { items: data, ...rest };
  }
  if (config.chartType === 'scatter') return { ...buildPivotScatter(config, results, model, weight) };
  if (config.chartType === 'duration') return { ...buildPivotDurationCurve(config, results, model, weight) };
  if (config.chartType === 'daily-profile') return { ...buildPivotDailyProfile(config, results, model, weight) };
  if (config.chartType === 'hbar' || config.chartType === 'grouped-bar') {
    return { ...buildPivotCategoryMulti(config, attrs, results, model, weight) };
  }
  return { ...buildPivotSeriesMulti(config, attrs, results, model, weight) };
}

/** Colours are left out: the browser takes a carrier's own colour from the open project, not from the run. */
function numbers(value: unknown): unknown {
  return JSON.parse(JSON.stringify(value, (key, v) => (['color', 'barColors', 'loading'].includes(key) ? undefined : v)));
}

describe('pivot: the card equals the server', () => {
  test.each(fixture.cases.map((c) => [c.name, c] as const))('%s', (_name, c) => {
    expect(numbers(card(c.config))).toEqual(numbers(c.expected));
  });
});
