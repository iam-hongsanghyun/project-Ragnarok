/**
 * The dam table of a hydro cascade: what a series entry becomes, how the rows reach the spec, and that a renamed or removed dam is
 * followed by the dams that flow into it.
 */
import React, { useState } from 'react';
import { afterEach, describe, expect, it, jest } from '@jest/globals';
import type { PlantField } from 'features/model/plants/api';
import { specFromValues } from './CompositeForm';
import { parseSeries, TableField, type TableRow } from './TableField';
import { button, click, mount, setValue, type Mounted } from 'shared/testing/dom';

jest.mock('features/model/plants/api');
jest.mock('features/model/p2x/api');

const col = (key: string, label: string, kind: PlantField['kind'], extra: Partial<PlantField> = {}): PlantField => ({ key, label, kind, default: null, advanced: false, ...extra });
const field = col('dams', 'Dams', 'table', { columns: [
  col('name', 'Dam', 'text'), col('downstream', 'Downstream dam', 'row', { blank: 'last dam' }), col('bus', 'Electricity bus', 'bus', { blank: 'default bus' }),
  col('turbineMw', 'Turbine capacity', 'number', { unit: 'MW', min: 0 }), col('inflowM3s', 'Natural inflow', 'series', { unit: 'm3/s' }), col('cyclicLevel', 'End level = start level', 'bool', { default: false }),
] });

describe('parseSeries', () => {
  it('reads a number, pasted values, a column reference and keeps a stored series', () => {
    expect(parseSeries(' 12.5 ')).toEqual({ value: 12.5 });
    expect(parseSeries('1\n2\r\n3')).toEqual({ value: [1, 2, 3] });
    expect(parseSeries('river_flow: upper dam')).toEqual({ value: { sheet: 'river_flow', column: 'upper dam' } });
    expect(parseSeries({ stored: 'c_up_inflow' })).toEqual({ value: { stored: 'c_up_inflow' } });
    expect(parseSeries('')).toEqual({});
    expect(parseSeries('1, x').error).toMatch(/one number per snapshot/);
  });
});

describe('specFromValues with a table', () => {
  it('omits blanks in every row and parses numbers and series', () => {
    const dams = [{ name: 'up', downstream: 'low', bus: '', turbineMw: '50', inflowM3s: '1 2 3', cyclicLevel: false }, { name: 'low', turbineMw: 20 }];
    expect(specFromValues([field], { dams })).toEqual({ error: null, spec: { dams: [{ name: 'up', downstream: 'low', turbineMw: 50, inflowM3s: [1, 2, 3], cyclicLevel: false }, { name: 'low', turbineMw: 20, cyclicLevel: false }] } });
  });
  it('names the dam of a wrong value', () => {
    expect(specFromValues([field], { dams: [{ name: 'up', inflowM3s: 'abc' }] }).error).toMatch(/^Dams, up: Natural inflow/);
  });
});

let mounted: Mounted | null = null;
afterEach(async () => { await mounted?.unmount(); mounted = null; });

describe('TableField', () => {
  it('adds a dam, and renaming or removing one is followed by the dams above it', async () => {
    let rows: TableRow[] = [{ name: 'up', downstream: 'low', inflowM3s: { stored: 'c_up_inflow' } }, { name: 'low' }];
    const Host = () => {
      const [r, setR] = useState(rows);
      return <TableField field={field} rows={r} buses={[{ name: 'grid' }]} onChange={(n) => { rows = n; setR(n); }} />;
    };
    mounted = await mount(<Host />);
    const root = mounted.container;
    expect(root.textContent).toContain('Turbine capacity (MW)');
    expect(root.textContent).toContain('series in generators-p_set, column c_up_inflow');
    expect(Array.from((root.querySelector('#cmp-dams-0-downstream') as HTMLSelectElement).options).map((o) => o.value)).toEqual(['', 'low']);

    await setValue(root.querySelector('#cmp-dams-1-name') as HTMLInputElement, 'lower');
    expect(rows.map((r) => [r.name, r.downstream])).toEqual([['up', 'lower'], ['lower', undefined]]);
    await click(button(root, 'Add dam'));
    expect(rows).toHaveLength(3);
    await click(root.querySelector('[aria-label="Remove dam lower"]'));
    expect(rows.map((r) => r.downstream)).toEqual(['', '']);
    await click(button(root, 'Replace'));
    expect(rows[0].inflowM3s).toBe('');
  });
});
