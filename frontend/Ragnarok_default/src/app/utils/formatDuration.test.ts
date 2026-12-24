import { describe, it, expect } from '@jest/globals';
import { formatClock, formatDuration, formatTimeRange, secondsBetween } from './formatDuration';

describe('formatTimeRange', () => {
  const now = new Date(2026, 11, 1, 20, 0, 0);
  const iso = (d: number, h: number, m: number, s = 0) => new Date(2026, 10 + Math.floor(d / 100), d % 100, h, m, s).toISOString();

  it('uses seconds and no date for a run from today', () => {
    const r = formatTimeRange(new Date(2026, 11, 1, 14, 2, 7).toISOString(), new Date(2026, 11, 1, 14, 9, 19).toISOString(), now);
    expect(r).toMatch(/^14.02.07 → 14.09.19$/);
  });

  it('names an earlier day once when the run ends the same day', () => {
    const r = formatTimeRange(iso(26, 13, 16), iso(26, 14, 20), now) as string;
    const [start, end] = r.split(' → ');
    expect(start).toMatch(/26/);
    expect(end).toMatch(/^14.20$/);
  });

  it('names both dates when the run crosses days', () => {
    const r = formatTimeRange(iso(27, 11, 2), iso(29, 12, 7), now) as string;
    const [start, end] = r.split(' → ');
    expect(start).toMatch(/27/);
    expect(end).toMatch(/29/);
  });
});

describe('formatDuration', () => {
  it('formats seconds, minutes, hours and days', () => {
    expect(formatDuration(0)).toBe('0s');
    expect(formatDuration(42.4)).toBe('42s');
    expect(formatDuration(432.5)).toBe('7m 13s');
    expect(formatDuration(60)).toBe('1m 00s');
    expect(formatDuration(3900)).toBe('1h 05m');
    expect(formatDuration(2 * 86400 + 3 * 3600)).toBe('2d 3h');
  });

  it('returns null for missing, negative or non-finite input', () => {
    expect(formatDuration(null)).toBeNull();
    expect(formatDuration(undefined)).toBeNull();
    expect(formatDuration(-1)).toBeNull();
    expect(formatDuration(Number.NaN)).toBeNull();
  });
});

describe('secondsBetween', () => {
  it('measures between two timestamps', () => {
    expect(secondsBetween('2026-12-01T09:00:00Z', '2026-12-01T09:07:12.5Z')).toBe(432.5);
  });

  it('measures to now while the end is missing (a running solve)', () => {
    const now = new Date('2026-12-01T09:01:00Z').getTime();
    expect(secondsBetween('2026-12-01T09:00:00Z', null, now)).toBe(60);
  });

  it('returns null without a start, on bad dates, or when the end precedes the start', () => {
    expect(secondsBetween(null, '2026-12-01T09:00:00Z')).toBeNull();
    expect(secondsBetween('nope', '2026-12-01T09:00:00Z')).toBeNull();
    expect(secondsBetween('2026-12-01T09:00:00Z', '2026-12-01T08:00:00Z')).toBeNull();
  });
});

describe('formatClock', () => {
  it('shows only the time on the same day and adds the date otherwise', () => {
    const now = new Date(2026, 11, 1, 18, 0, 0);
    const sameDay = formatClock(new Date(2026, 11, 1, 14, 2, 7).toISOString(), now);
    const earlier = formatClock(new Date(2026, 10, 28, 14, 2, 7).toISOString(), now);
    expect(sameDay).toMatch(/14.02.07/);
    expect(earlier).toMatch(/14.02/);
    expect(earlier).not.toMatch(/14.02.07/);
    expect(earlier).not.toBe(sameDay);
  });

  it('returns null for missing or invalid input', () => {
    expect(formatClock(null)).toBeNull();
    expect(formatClock('not a date')).toBeNull();
  });
});
