import { describe, it, expect } from '@jest/globals';
// applyAdjustments / revertAdjustments now live in backend/tools/forge/helpers.py;
// their parity tests are in backend/tests/model/test_forge_build_helpers.py.
import {
  columnsOf,
  matchCount,
  rowMatches,
  uniqueValues,
} from './adjust';
import { WorkbookModel } from 'app/types';

const model = {
  generators: [
    { name: 'g1', carrier: 'gas', province: 'Graubünden', p_nom: 100 },
    { name: 'g2', carrier: 'gas', province: 'Zürich', p_nom: 200 },
    { name: 'g3', carrier: 'coal', province: 'Graubünden', p_nom: 300 },
    { name: 'g4', carrier: 'gas', province: 'Graubünden' }, // no p_nom
  ],
} as unknown as WorkbookModel;

describe('columnsOf / uniqueValues', () => {
  it('lists the union of columns incl. non-PyPSA ones (province)', () => {
    expect(columnsOf(model.generators)).toEqual(['carrier', 'name', 'p_nom', 'province']);
  });
  it('lists distinct non-blank values of a column', () => {
    expect(uniqueValues(model.generators, 'carrier')).toEqual(['coal', 'gas']);
    expect(uniqueValues(model.generators, 'province')).toEqual(['Graubünden', 'Zürich']);
    expect(uniqueValues(model.generators, 'missing')).toEqual([]);
  });
});

describe('rowMatches', () => {
  it('ANDs equality filters; blank filters are no-ops', () => {
    const row = model.generators[0];
    expect(rowMatches(row, [{ column: 'carrier', value: 'gas' }])).toBe(true);
    expect(rowMatches(row, [{ column: 'carrier', value: 'gas' }, { column: 'province', value: 'Graubünden' }])).toBe(true);
    expect(rowMatches(row, [{ column: 'carrier', value: 'coal' }])).toBe(false);
    expect(rowMatches(row, [{ column: '', value: '' }])).toBe(true);
  });
});

describe('matchCount', () => {
  it('counts rows matching the filters', () => {
    expect(matchCount(model, 'generators', [{ column: 'carrier', value: 'gas' }])).toBe(3);
    expect(matchCount(model, 'generators', [{ column: 'carrier', value: 'gas' }, { column: 'province', value: 'Graubünden' }])).toBe(2);
  });
});
