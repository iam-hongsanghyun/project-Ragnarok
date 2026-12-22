/**
 * The dam table of a hydro cascade: what a series entry becomes, how the rows reach the spec, and that a renamed or removed dam is
 * followed by the dams that flow into it.
 */
import React, { useState } from 'react';
import { afterEach, describe, expect, it, jest } from '@jest/globals';
import type { PlantField } from 'features/model/plants/api';
import { specFromValues } from './CompositeForm';
import { parseSeries, rowNames, TableField, withTable, type TableRow } from './TableField';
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

const ways = [
  col('configurations', 'Operating configurations', 'table', { columns: [col('name', 'Configuration', 'text'), col('maxMw', 'Maximum output', 'number')] }),
  col('transitions', 'Transitions', 'table', { of: 'configurations', noun: 'Transition', columns: [
    col('from', 'From', 'row', { of: 'configurations', also: ['off'] }), col('to', 'To', 'row', { of: 'configurations', also: ['off'] }), col('cost', 'Cost', 'number')] }),
  col('startConfiguration', 'Configuration before the start', 'row', { of: 'configurations', also: ['off'] }),
];

describe('a table that others refer to', () => {
  const values = {
    configurations: [{ name: '1 GT' }, { name: '1 GT + ST' }],
    transitions: [{ from: 'off', to: '1 GT' }, { from: '1 GT', to: '1 GT + ST', cost: 5 }, { from: '1 GT + ST', to: 'off' }],
    startConfiguration: '1 GT',
  };
  it('offers the rows of the other table and the fixed choices', () => {
    expect(rowNames(ways[2], values)).toEqual(['1 GT', '1 GT + ST', 'off']);
  });
  it('is followed when a row is renamed', () => {
    const out = withTable(ways, values, 'configurations', [{ name: 'open' }, { name: '1 GT + ST' }]);
    expect(out.transitions).toEqual([{ from: 'off', to: 'open' }, { from: 'open', to: '1 GT + ST', cost: 5 }, { from: '1 GT + ST', to: 'off' }]);
    expect(out.startConfiguration).toBe('open');
  });
  it('takes the transitions of a removed row along and frees the start', () => {
    const out = withTable(ways, values, 'configurations', [{ name: '1 GT + ST' }]);
    expect(out.transitions).toEqual([{ from: '1 GT + ST', to: 'off' }]);
    expect(out.startConfiguration).toBe('');
  });
  it('leaves the others alone when a row is added, or another column changes', () => {
    expect(withTable(ways, values, 'configurations', [...values.configurations, { name: '' }]).transitions).toBe(values.transitions);
    expect(withTable(ways, values, 'configurations', [{ name: '1 GT', maxMw: 5 }, { name: '1 GT + ST' }]).transitions).toBe(values.transitions);
  });
  it('names a transition by its two ends and picks them from the other table', async () => {
    mounted = await mount(<TableField field={ways[1]} rows={values.transitions} buses={[]} values={values} onChange={() => undefined} />);
    expect(Array.from(mounted.container.querySelectorAll('legend')).map((l) => l.textContent)).toEqual(['off → 1 GT', '1 GT → 1 GT + ST', '1 GT + ST → off']);
    expect(Array.from((mounted.container.querySelector('#cmp-transitions-0-from') as HTMLSelectElement).options).map((o) => o.value)).toEqual(['', '1 GT', '1 GT + ST', 'off']);
    expect(button(mounted.container, 'Add transition')).toBeTruthy();
  });
});
