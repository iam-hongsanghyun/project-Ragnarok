import { expect, test } from '@jest/globals';
import { existsIn } from './age';

test.each([
  [2030, 10, 2029, false], [2030, 10, 2030, true], [2030, 10, 2039, true], [2030, 10, 2040, false], [2030, null, 2100, true],
  [null, null, 2030, true], ['', 40, 2030, false], [2030, 0, 2030, false],
])('build_year %p, lifetime %p, year %p: %p, as the solve reads it', (built, life, year, there) => {
  expect(existsIn(built, life, year)).toBe(there);
});
