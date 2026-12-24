import { describe, it, expect } from '@jest/globals';
import { estimateText, formatApprox, partLabel, progressDetail, progressLabel, progressPercent } from './runProgress';

describe('formatApprox', () => {
  it('rounds to what an approximation can claim', () => {
    expect(formatApprox(2)).toBe('5s');
    expect(formatApprox(41)).toBe('40s');
    expect(formatApprox(58)).toBe('1m');
    expect(formatApprox(432.5)).toBe('7m');
    expect(formatApprox(3900)).toBe('1h 05m');
    expect(formatApprox(183600)).toBe('2d 3h');
  });
  it('is null for unusable input', () => {
    expect(formatApprox(null)).toBeNull();
    expect(formatApprox(-1)).toBeNull();
    expect(formatApprox(NaN)).toBeNull();
  });
});

describe('progressLabel', () => {
  it('names the phase', () => {
    expect(progressLabel({ phase: 'building' })).toBe('Building model');
    expect(progressLabel({ phase: 'solving', solveIndex: 1 })).toBe('Solving');
    expect(progressLabel({ phase: 'crossover', solveIndex: 1 })).toBe('Crossover');
    expect(progressLabel({ phase: 'results', solveIndex: 53, solveCount: 53 })).toBe('Storing results');
  });
  it('names the rolling window, the next one while building', () => {
    expect(progressLabel({ phase: 'solving', solveIndex: 8, solveCount: 53 })).toBe('Solving window 8 of 53');
    expect(progressLabel({ phase: 'building', solveIndex: 8, solveCount: 53 })).toBe('Building model, window 9 of 53');
    expect(progressLabel({ phase: 'building', solveIndex: null, solveCount: 53 })).toBe('Building model, window 1 of 53');
  });
  it('names the stage of a chain run', () => {
    expect(progressLabel({ phase: 'solving', part: 'ST', solveIndex: 8, solveCount: 53 })).toBe('ST: Solving window 8 of 53');
  });
  it('numbers repeated solves whose total is unknown', () => {
    expect(progressLabel({ phase: 'solving', solveIndex: 3 })).toBe('Solving (solve 3)');
  });
});

describe('investment periods side by side', () => {
  it('counts the finished ones and says where each one is', () => {
    const parts = [
      { name: '2030', status: 'done' },
      { name: '2040', status: 'running', progress: { phase: 'solving', part: 'ST 2040', solveIndex: 2, solveCount: 5 } },
      { name: '2050', status: 'waiting' },
      { name: '2060', status: 'error' },
    ] as const;
    expect(progressLabel({ phase: 'solving', parts: [...parts] })).toBe('Periods: 2 of 4 finished');
    expect(parts.map((p) => partLabel(p))).toEqual(['2030: done', 'ST 2040: Solving window 2 of 5', '2050: waiting', '2060: failed']);
  });
});

describe('progressDetail and progressPercent', () => {
  it('interior point: iteration, error and a percentage', () => {
    const p = { phase: 'solving', method: 'ipm', iteration: 24, error: 0.0112, fraction: 0.681 } as const;
    expect(progressDetail(p)).toBe('iteration 24, error 1.1e-2');
    expect(progressPercent(p)).toBe(68);
  });
  it('simplex: iterations only', () => {
    const p = { phase: 'solving', method: 'simplex', iteration: 30123 } as const;
    expect(progressDetail(p)).toBe('simplex iteration 30,123');
    expect(progressPercent(p)).toBeNull();
  });
  it('MILP: the gap only', () => {
    expect(progressDetail({ phase: 'solving', method: 'mip', gap: null })).toBe('no integer solution yet');
    const p = { phase: 'solving', method: 'mip', gap: 0.0053 } as const;
    expect(progressDetail(p)).toBe('gap 0.53%');
    expect(progressPercent(p)).toBeNull();
  });
  it('says nothing when the solver does', () => {
    expect(progressDetail({ phase: 'solving', method: null })).toBeNull();
  });
});

describe('estimateText', () => {
  it('is null without comparable runs', () => {
    expect(estimateText(null)).toBeNull();
    expect(estimateText(undefined)).toBeNull();
  });
  it('states the past, with the spread in the tooltip', () => {
    const e = estimateText({ seconds: 720, lowSeconds: 600, highSeconds: 900, runs: 3 });
    expect(e?.text).toBe('similar runs took about 12m');
    expect(e?.title).toContain('From 3 runs');
    expect(e?.title).toContain('10m to 15m');
  });
});
