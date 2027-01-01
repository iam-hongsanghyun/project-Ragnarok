import { expect, test } from '@jest/globals';
import { cloneSchedule } from './carbonLibrary';

test('a curve keeps the month a price starts in, in order of time', () => {
  expect(cloneSchedule([{ year: 2030, month: 7, price: 9 }, { year: 2030, price: 5 }])).toEqual([
    { year: 2030, price: 5 },
    { year: 2030, month: 7, price: 9 },
  ]);
});
