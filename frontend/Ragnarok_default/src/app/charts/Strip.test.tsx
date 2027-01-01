import { describe, test, expect } from '@jest/globals';
import { maintenanceSpans, segmentTotal } from './Strip';

describe('maintenance spans', () => {
  test('on-runs keep their start index', () => {
    const segs = [{ on: false, length: 3 }, { on: true, length: 2 }, { on: false, length: 4 }, { on: true, length: 1 }];
    expect(maintenanceSpans(segs)).toEqual([{ start: 3, length: 2 }, { start: 9, length: 1 }]);
    expect(segmentTotal(segs)).toBe(10);
  });
});
