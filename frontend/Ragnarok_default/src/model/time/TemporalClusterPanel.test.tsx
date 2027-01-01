import { describe, test, expect } from '@jest/globals';
import { temporalInputError } from './TemporalClusterPanel';

describe('temporal input', () => {
  test('validates per method', () => {
    expect(temporalInputError({ method: 'resample', offset: ' ' })).toMatch(/offset/i);
    expect(temporalInputError({ method: 'resample', offset: '3h' })).toBeNull();
    expect(temporalInputError({ method: 'downsample', stride: 1 })).toMatch(/stride/i);
    expect(temporalInputError({ method: 'segment', numSegments: 0 })).toMatch(/segments/i);
    expect(temporalInputError({ method: 'segment', numSegments: 8 })).toBeNull();
  });
});
