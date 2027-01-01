/**
 * Sampled snapshot blocks config — clamp rules and preview math.
 *
 * computeSamplingPreview must apply the SAME clamp/truncate rules as the
 * backend index builder (backend/run/engine/sampling.py); the fixtures here mirror
 * backend/tests/model/test_sampling.py so the UI summary matches the solver.
 */
import { describe, test, expect } from '@jest/globals';
import {
  computeSamplingPreview,
  defaultSamplingConfig,
  missingSampling,
  normalizeSamplingConfig,
  readSamplingConfigFromModel,
  writeSamplingConfigToModel,
} from './sampling';
import type { SamplingConfig, WorkbookModel } from 'app/types';

const cfg = (patch: Partial<SamplingConfig> = {}): SamplingConfig => ({
  ...defaultSamplingConfig(),
  enabled: true,
  ...patch,
});

describe('computeSamplingPreview (mirrors backend sample_block_indices)', () => {
  test('count mode exact partition: W = N×B', () => {
    const p = computeSamplingPreview(12, cfg({ mode: 'count', blockSize: 6, blockCount: 2 }));
    expect(p).toEqual({ sampledSnapshots: 12, blockCount: 2, scale: 1 });
  });

  test('count mode equally spaced across a larger window', () => {
    const p = computeSamplingPreview(100, cfg({ mode: 'count', blockSize: 10, blockCount: 3 }));
    expect(p!.blockCount).toBe(3);
    expect(p!.sampledSnapshots).toBe(30);
    expect(p!.scale).toBeCloseTo(100 / 30, 6);
  });

  test('count mode clamps block count when N×B > W', () => {
    const p = computeSamplingPreview(20, cfg({ mode: 'count', blockSize: 8, blockCount: 5 }));
    expect(p!.blockCount).toBe(2);
    expect(p!.sampledSnapshots).toBe(16);
  });

  test('block larger than window degenerates to full window', () => {
    const p = computeSamplingPreview(10, cfg({ mode: 'count', blockSize: 50, blockCount: 3 }));
    expect(p).toEqual({ sampledSnapshots: 10, blockCount: 1, scale: 1 });
  });

  test('gap mode: period B+G with truncated trailing block', () => {
    const p = computeSamplingPreview(25, cfg({ mode: 'gap', blockSize: 4, gapSnapshots: 6 }));
    expect(p!.blockCount).toBe(3);
    expect(p!.sampledSnapshots).toBe(12);
  });

  test('no in-block stride: the blocks are consecutive rows of the workbook as it stands', () => {
    const p = computeSamplingPreview(24, cfg({ mode: 'count', blockSize: 6, blockCount: 2 }));
    expect(p!.sampledSnapshots).toBe(12);
    expect(p!.scale).toBeCloseTo(2, 6);
  });

  test('the headline example: 4×168 of 8760', () => {
    const p = computeSamplingPreview(8760, cfg({ mode: 'count', blockSize: 168, blockCount: 4 }));
    expect(p!.blockCount).toBe(4);
    expect(p!.sampledSnapshots).toBe(672);
    expect(p!.scale).toBeCloseTo(8760 / 672, 4);
  });

  test('empty window yields a no-op preview', () => {
    expect(computeSamplingPreview(0, cfg({ mode: 'count', blockSize: 6, blockCount: 2 }))).toEqual({ sampledSnapshots: 0, blockCount: 0, scale: 1 });
  });

  test('average mode: one block, blockCount = periods folded', () => {
    const p = computeSamplingPreview(8760, cfg({ mode: 'average', blockSize: 168 }));
    expect(p!.sampledSnapshots).toBe(168);
    expect(p!.blockCount).toBe(Math.ceil(8760 / 168)); // 53 periods (8760/168 = 52.14)
    expect(p!.scale).toBeCloseTo(8760 / 168, 4);
  });

  test('normalize accepts average mode', () => {
    const n = normalizeSamplingConfig(cfg({ mode: 'average' }));
    expect(n.mode).toBe('average');
  });
});

describe('a sample with something missing', () => {
  test('names what its mode needs, fills in nothing and shows no preview', () => {
    expect(missingSampling(cfg())).toEqual(['the kind of sampling', 'the block size']);
    expect(missingSampling(cfg({ mode: 'gap', blockSize: 6 }))).toEqual(['the gap']);
    expect(computeSamplingPreview(24, cfg({ mode: 'count', blockSize: 6 }))).toBeNull();
  });
});

describe('normalize + model sheet round-trip', () => {
  test('normalize clamps invalid values', () => {
    const n = normalizeSamplingConfig({
      enabled: true, mode: 'bogus' as any, blockSize: -3, blockCount: 0, gapSnapshots: -1,
    } as SamplingConfig);
    expect(n.mode).toBeNull();
    expect(n.blockSize).toBeGreaterThanOrEqual(1);
    expect(n.blockCount).toBeGreaterThanOrEqual(1);
    expect(n.gapSnapshots).toBe(0);
  });

  test('write then read returns the same config', () => {
    const original = cfg({ mode: 'gap', blockSize: 96, gapSnapshots: 500 });
    const model = writeSamplingConfigToModel({} as WorkbookModel, original);
    const restored = readSamplingConfigFromModel(model);
    expect(restored).toEqual(normalizeSamplingConfig(original));
  });

  test('missing sheet falls back to defaults (disabled)', () => {
    const restored = readSamplingConfigFromModel({} as WorkbookModel);
    expect(restored.enabled).toBe(false);
    expect(restored).toEqual(defaultSamplingConfig());
  });
});

describe('effectiveSpanMs (chart x-label granularity for sparse blocks)', () => {
  const { effectiveSpanMs } = require('results/results/analytics/logic/analytics');
  const HOUR = 3_600_000;

  function hourly(start: Date, n: number): Array<{ timestamp: string }> {
    return Array.from({ length: n }, (_, i) => ({
      timestamp: new Date(start.getTime() + i * HOUR).toISOString(),
    }));
  }

  test('contiguous hourly data keeps roughly the raw span', () => {
    const rows = hourly(new Date('2030-01-01T00:00:00Z'), 48);
    const span = effectiveSpanMs(rows);
    expect(span).toBeCloseTo(48 * HOUR, -5);
  });

  test('sampled blocks ignore the gap deltas (median-based)', () => {
    // 4 blocks of 168 hourly rows spread across a year: raw span ~8760 h,
    // effective span must stay near 672 h so labels keep hour granularity.
    const rows: Array<{ timestamp: string }> = [];
    for (let b = 0; b < 4; b++) {
      rows.push(...hourly(new Date(Date.UTC(2030, b * 3, 1)), 168));
    }
    const span = effectiveSpanMs(rows);
    expect(span).toBeCloseTo(672 * HOUR, -7);
    expect(span).toBeLessThan(1000 * HOUR);
  });

  test('fewer than 2 timestamps yields 0', () => {
    expect(effectiveSpanMs([])).toBe(0);
    expect(effectiveSpanMs([{ timestamp: '2030-01-01T00:00:00Z' }])).toBe(0);
  });
});

describe('scaleStartUpCosts (sparse: only OFF is carried)', () => {
  test('the default (on) leaves the key out, so an untouched preset is unchanged', () => {
    expect('scaleStartUpCosts' in normalizeSamplingConfig(cfg())).toBe(false);
    expect('scaleStartUpCosts' in normalizeSamplingConfig(cfg({ scaleStartUpCosts: true }))).toBe(false);
  });

  test('off survives the normaliser and the workbook sheet round trip', () => {
    const off = cfg({ scaleStartUpCosts: false });
    expect(normalizeSamplingConfig(off).scaleStartUpCosts).toBe(false);
    const model = writeSamplingConfigToModel({} as WorkbookModel, off);
    expect(readSamplingConfigFromModel(model).scaleStartUpCosts).toBe(false);
    const on = writeSamplingConfigToModel({} as WorkbookModel, cfg());
    expect('scaleStartUpCosts' in (on.RAGNAROK_Sampling[0] ?? {})).toBe(false);
    expect(readSamplingConfigFromModel(on).scaleStartUpCosts).toBeUndefined();
  });
});
