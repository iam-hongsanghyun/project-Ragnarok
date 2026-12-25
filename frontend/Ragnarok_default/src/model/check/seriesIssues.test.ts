import { describe, test, expect } from '@jest/globals';
import React, { act } from 'react';
import { createRoot } from 'react-dom/client';
import { normSnapshot, sessionSeriesIssues, useModelIssues } from './useModelIssues';
import { createEmptyWorkbook } from 'app/workbook/workbook';
import { ModelIssue } from 'app/validation/issue';

(globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

describe('snapshot label comparison is wall-clock text', () => {
  test('the DST hour is neither collapsed nor shifted, whatever the process zone', () => {
    expect(normSnapshot('2024-03-31 02:00:00')).toBe('2024-03-31T02:00:00');
    expect(normSnapshot('2024-03-31T02:00')).toBe('2024-03-31T02:00:00');
    expect(normSnapshot('2024-10-27T02:00:00')).not.toBe(normSnapshot('2024-10-27T03:00:00'));
    expect(normSnapshot('2024-01-01')).toBe('2024-01-01T00:00:00');
    expect(normSnapshot('now')).toBe('now');
    expect(normSnapshot('7')).toBe('7');
  });
});

describe('sessionSeriesIssues (series checks on a loaded model)', () => {
  test('flags unknown columns and a row count off the snapshot axis', () => {
    const model = createEmptyWorkbook();
    model.generators = [{ name: 'g1' }];
    model.snapshots = [{ snapshot: 't0' }, { snapshot: 't1' }, { snapshot: 't2' }];
    const issues = sessionSeriesIssues(model, [
      { name: 'generators-p_max_pu', kind: 'series', rowCount: 2, columns: ['snapshot', 'g1', 'ghost'] },
      { name: 'buses', kind: 'static', rowCount: 4, columns: ['name'] },
    ]);
    expect(issues.map((i) => i.message)).toEqual([
      expect.stringContaining('Row count 2 differs from the snapshot count 3'),
      '"ghost" does not exist in generators',
    ]);
    expect(issues[1].severity).toBe('error');
  });
});

describe('a value below 0', () => {
  test('is information for a factor, a cost or a load, and an error for a size', () => {
    const model = createEmptyWorkbook();
    model.snapshots = [{ snapshot: '2030-01-01T00:00:00' }];
    model.buses = [{ name: 'b' }];
    model.carriers = [{ name: 'beccs', co2_emissions: -0.2 }];
    model.loads = [{ name: 'l', bus: 'b', p_set: -5 }];
    model.generators = [{ name: 'g', bus: 'b', carrier: 'beccs', p_nom: -1, marginal_cost: -3 }];
    let issues: ModelIssue[] = [];
    const Probe = () => { issues = useModelIssues(model); return null; };
    act(() => { createRoot(document.createElement('div')).render(React.createElement(Probe)); });
    const found = issues.filter((i) => /below 0|negative/.test(i.message)).map((i) => [i.sheet, i.col, i.severity]);
    expect(found).toHaveLength(4);
    expect(found).toEqual(expect.arrayContaining([
      ['carriers', 'co2_emissions', 'info'], ['loads', 'p_set', 'info'], ['generators', 'marginal_cost', 'info'], ['generators', 'p_nom', 'error'],
    ]));
  });
});
