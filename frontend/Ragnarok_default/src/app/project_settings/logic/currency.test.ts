import { describe, expect, it } from '@jest/globals';
import { currencyPair } from './currency';

describe('currencyPair', () => {
  it.each([
    [undefined, undefined, 'USD', '$'], ['KRW', undefined, 'KRW', '₩'], ['EUR', '$', 'EUR', '€'], [undefined, '€', 'EUR', '€'],
    ['KRW', 'W', 'KRW', 'W'],
  ])('%s and %s are %s %s', (code, symbol, currencyCode, currencySymbol) => {
    expect(currencyPair(code, symbol)).toEqual({ currencyCode, currencySymbol });
  });
});
