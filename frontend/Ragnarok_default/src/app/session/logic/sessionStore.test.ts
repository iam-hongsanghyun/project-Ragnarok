import { expect, test } from '@jest/globals';
import { nameFromControls, windowOfControls, SessionControls } from './sessionStore';

test('saved controls name a session only when they were saved in it', () => {
  const controls = { filename: 'plan_2040', sessionId: 'default' } as SessionControls;
  expect(nameFromControls(controls, 'default')).toBe('plan_2040');
  expect(nameFromControls(controls, 'bifrost')).toBeUndefined();
  expect(nameFromControls({ ...controls, sessionId: undefined }, 'bifrost')).toBeUndefined();
  expect(nameFromControls(null, 'default')).toBeUndefined();
});

test('controls without a run window, left by another project, give the whole model', () => {
  const controls = { snapshotStart: 2, snapshotEnd: 5 } as SessionControls;
  expect(windowOfControls(controls, 24)).toEqual({ snapshotStart: 2, snapshotEnd: 5 });
  expect(windowOfControls({ carbonPrice: 7 } as SessionControls, 24)).toEqual({ snapshotStart: 0, snapshotEnd: 24 });
});
