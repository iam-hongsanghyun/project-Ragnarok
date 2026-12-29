import { expect, it } from '@jest/globals';
import { readPrice } from './CarbonScheduleChart';

it('reads a price from the chart to a hundredth of what is shown', () => {
  expect(readPrice(37.4, 120)).toBe(37);
  expect(readPrice(1.23456, 5)).toBe(1.23);
  expect(readPrice(-0.4567, 0.9)).toBe(-0.457);
  expect(readPrice(12345.6, 50000)).toBe(12346);
});
