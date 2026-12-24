import { describe, expect, it } from '@jest/globals';
import { hourly } from './hourly';

describe('hourly', () => {
  it('repeats a value for every hour its snapshot stands for', () => {
    expect(hourly([41, 52], [2, 3])).toEqual([41, 41, 52, 52, 52]);
    expect(hourly([41, 52], [])).toEqual([41, 52]);
  });
  it('gives nothing where the hours are not whole', () => {
    expect(hourly([41, 52], [0.5, 0.5])).toBeNull();
  });
});
