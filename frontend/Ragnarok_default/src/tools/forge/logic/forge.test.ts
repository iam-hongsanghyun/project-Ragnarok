import { describe, test, expect } from '@jest/globals';
import { cellsToRound, numericColumns } from './transforms';
import { buildTargets, sheetSnappable } from 'model/build/logic/snap';
import { nonEmptySheets, roundFindings, snapFindings } from './validate';
import type { GridRow, WorkbookModel } from 'app/types';

describe('forge/transforms', () => {
  const rows: GridRow[] = [
    { name: 'a', p: 1.234, q: '5.678', s: 'abc' },
    { name: 'b', p: 2.0 },
  ];

  test('numericColumns: only all-numeric, non-name columns', () => {
    expect(numericColumns(rows)).toEqual(['p', 'q']);
  });

  test('cellsToRound counts numbers and numeric strings with more digits', () => {
    expect(cellsToRound(rows, ['p', 'q', 's'], 'round', 1)).toBe(2); // not the text, not the whole number
    expect(cellsToRound(rows, ['p'], 'ceil', 0)).toBe(1);
    expect(cellsToRound(rows, ['p', 'q'], 'floor', 3)).toBe(0);
  });
});

// The nearest-bus snap (haversine, buffer, bus0/bus1 anchors) is backend code now
// (backend/model/build/snap.py); its parity tests are in
// backend/tests/model/test_forge_build_helpers.py. Only the render-time helpers stay here.
describe('forge/snap', () => {
  test('buildTargets reads x=lon, y=lat from named rows', () => {
    const targets = buildTargets([{ name: 'A', x: 0, y: 0 }, { name: 'B', x: 1, y: 0 }, { name: 'nocoord' }]);
    expect(targets.map((t) => t.name)).toEqual(['A', 'B']);
    expect(targets[1]).toMatchObject({ lat: 0, lon: 1 });
  });

  test('sheetSnappable detects any coordinate anchor', () => {
    expect(sheetSnappable([{ name: 'g', x: 1, y: 2 }])).toBe(true);
    expect(sheetSnappable([{ name: 'g', bus: 'A' }])).toBe(false);
  });
});

describe('forge/validate', () => {
  test('nonEmptySheets lists only sheets that hold rows', () => {
    const model = {
      buses: [{ name: 'A' }],
      generators: [],
      snapshots: [{ snapshot: 't' }],
    } as unknown as WorkbookModel;
    expect(nonEmptySheets(model).sort()).toEqual(['buses', 'snapshots']);
  });

  test('roundFindings reports values not at the chosen precision', () => {
    const model = {
      generators: [{ name: 'g', p_nom: 1.234, capital_cost: 5 }],
    } as unknown as WorkbookModel;
    const f = roundFindings(model, 1, 1e7, 1e-6);
    expect(f).toHaveLength(1); // p_nom needs rounding; capital_cost already integral
    expect(f[0]).toMatchObject({ sheet: 'generators' });
    expect(f[0].message).toContain('p_nom');
  });

  test('roundFindings flags magnitude outliers', () => {
    const model = { generators: [{ name: 'g', capital_cost: 20000000 }] } as unknown as WorkbookModel;
    const f = roundFindings(model, 2, 1e7, 1e-6);
    expect(f).toHaveLength(1);
    expect(f[0].message).toContain('very large');
  });

  test('snapFindings reports coordinate rows with missing / unknown bus', () => {
    const model = {
      buses: [{ name: 'A', x: 0, y: 0 }],
      generators: [
        { name: 'g1', x: 0.1, y: 0, bus: '' }, // missing bus
        { name: 'g2', x: 0.2, y: 0, bus: 'ZZZ' }, // unknown bus
        { name: 'g3', x: 0.3, y: 0, bus: 'A' }, // already connected
      ],
    } as unknown as WorkbookModel;
    const f = snapFindings(model);
    expect(f).toHaveLength(1);
    expect(f[0].sheet).toBe('generators');
    expect(f[0].message).toContain('1 with coordinates & no bus');
    expect(f[0].message).toContain('1 referencing an unknown bus');
  });
});
