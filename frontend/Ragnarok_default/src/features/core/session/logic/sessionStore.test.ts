import { expect, test } from '@jest/globals';
import { nameFromControls, SessionControls } from './sessionStore';

test('saved controls name a session only when they were saved in it', () => {
  const controls = { filename: 'plan_2040', sessionId: 'default' } as SessionControls;
  expect(nameFromControls(controls, 'default')).toBe('plan_2040');
  expect(nameFromControls(controls, 'bifrost')).toBeUndefined();
  expect(nameFromControls({ ...controls, sessionId: undefined }, 'bifrost')).toBeUndefined();
  expect(nameFromControls(null, 'default')).toBeUndefined();
});
