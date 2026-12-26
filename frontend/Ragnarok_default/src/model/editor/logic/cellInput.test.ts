import { describe, expect, it } from '@jest/globals';
import { inferInputValue, refusedText } from './cellInput';

const edit = (raw: string, current: number | string) => ({ col: 'p_nom', raw, current, value: inferInputValue(raw, current) });

describe('a text typed into a cell', () => {
  it('empties a number cell, also when it is only spaces', () => {
    expect([inferInputValue('', 5), inferInputValue('  ', 5)]).toEqual(['', '']);
  });

  it('keeps the number and says so when the text is not a number', () => {
    expect(edit('12 MW', 5).value).toBe(5);
    expect(refusedText([edit('12 MW', 5)])).toBe('"12 MW" is not a number, so p_nom stays 5.');
    expect(refusedText([edit('a', 5), edit('7', 5), edit('b', 6)])).toBe('"a" is not a number, so p_nom stays 5. 1 more cell(s) kept their number for the same reason.');
  });

  it('has nothing to say when the text was taken', () => {
    expect(refusedText([edit('5', 5), edit('', 5), edit('gas', 'coal')])).toBe('');
  });
});
