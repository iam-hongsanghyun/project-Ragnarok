import { describe, expect, test } from '@jest/globals';
import { busColours, change, mw, type Plan, withNumber, yearsOf } from './plan';

describe('plan of a potential', () => {
  test('a change keeps the other fields and the old plan', () => {
    const plan = { cut: { sizeMw: { solar: 100 }, byClass: true, wholeUnits: false } } as unknown as Plan;
    const next = change(plan, 'cut', { sizeMw: withNumber(plan.cut.sizeMw, 'wind', 50) });
    expect(next.cut).toEqual({ sizeMw: { solar: 100, wind: 50 }, byClass: true, wholeUnits: false });
    expect(plan.cut.sizeMw).toEqual({ solar: 100 });
  });

  test('an emptied box is not stated, a zero is', () => {
    expect(withNumber({ solar: 1 }, 'solar', null)).toEqual({});
    expect(withNumber({}, 'solar', 0)).toEqual({ solar: 0 });
  });

  test('years are read from any list, once and in order', () => {
    expect(yearsOf('2040; 2030, 2030 and 20')).toEqual([2030, 2040]);
    expect(yearsOf('')).toEqual([]);
  });

  test('a bus keeps its colour, and MW are short', () => {
    const colour = busColours(['A', 'B']);
    expect(colour('A')).toBe(colour('A'));
    expect(colour('A')).not.toBe(colour('B'));
    expect([mw(950), mw(12.345), mw(1234.6)]).toEqual(['950', '12.35', '1,235']);
  });
});
