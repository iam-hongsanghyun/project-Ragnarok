import { describe, test, expect } from '@jest/globals';
import { growthLimitHint } from './growthLimitHint';

describe('growthLimitHint (P27)', () => {
  test('mirrors check_growth_limits', () => {
    expect(growthLimitHint('max_growth', '', false)).toBeNull();
    expect(growthLimitHint('max_growth', Infinity, false)).toBeNull();
    expect(growthLimitHint('max_relative_growth', 0, false)).toBeNull();
    expect(growthLimitHint('max_growth', -1, true)?.severity).toBe('error');
    expect(growthLimitHint('max_growth', 100, false)?.severity).toBe('warning');
    expect(growthLimitHint('max_growth', 100, true)).toBeNull();
  });
});
