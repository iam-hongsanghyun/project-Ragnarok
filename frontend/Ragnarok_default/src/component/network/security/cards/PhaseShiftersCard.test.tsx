import { describe, test, expect } from '@jest/globals';
import { phaseShiftPoints } from './PhaseShiftersCard';

describe('phase shift chart', () => {
  test('bounds set the y range (max at top)', () => {
    const row = {
      name: 't', phaseShiftMinDeg: -10, phaseShiftMaxDeg: 10, meanDeg: 0, minDeg: -10, maxDeg: 5, shareAtBound: 0.5,
      series: [{ snapshot: 'a', phaseShiftDeg: -10 }, { snapshot: 'b', phaseShiftDeg: 10 }],
    };
    const { points, yOf } = phaseShiftPoints(row, 100, 50);
    expect(points).toBe('0.0,50.0 100.0,0.0');
    expect(yOf(0)).toBe(25);
  });
});
