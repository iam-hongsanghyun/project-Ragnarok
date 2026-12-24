import React from 'react';
import { afterEach, beforeEach, expect, jest, test } from '@jest/globals';
import { act } from 'react';
import { SESSION_MODEL_SAVED_EVENT } from 'app/session/api/session';
import { mount, type Mounted } from 'app/testing/dom';
import { SettingProblemsBanner, SettingProblemsNote } from './SettingProblems';
import { APP_STATE_SAVED_EVENT } from '../app/project_settings/logic/appState';
import { useSettingProblemsSync } from './useSettingProblems';

let answer: { setting: string; reason: string }[] = [];
let mounted: Mounted | null = null;
const realFetch = global.fetch;

function App({ onOpen }: { onOpen: (s: string) => void }) {
  useSettingProblemsSync();
  return (
    <>
      <div data-testid="note"><SettingProblemsNote section="sclopf" label={(s) => `section ${s}`} onOpen={onOpen} /></div>
      <div data-testid="banner"><SettingProblemsBanner onOpen={onOpen} /></div>
    </>
  );
}

beforeEach(() => {
  answer = [];
  global.fetch = jest.fn(async () => ({ ok: true, json: async () => ({ problems: answer }) })) as unknown as typeof fetch;
});
afterEach(async () => { await mounted?.unmount(); mounted = null; global.fetch = realFetch; });

const click = (label: string) => act(async () => {
  Array.from(mounted!.container.querySelectorAll('button')).find((b) => b.textContent === label)!.click();
});
const text = (id: string) => mounted!.container.querySelector(`[data-testid=${id}]`)!.textContent ?? '';

test('the reason appears beside the setting after it was saved, and goes when it is put right', async () => {
  const onOpen = jest.fn();
  mounted = await mount(<App onOpen={onOpen} />);
  expect(global.fetch).toHaveBeenCalledTimes(1);
  expect(text('note') + text('banner')).toBe('');

  answer = [
    { setting: 'securityConstrainedConfig', reason: 'branchOutages names L9.' },
    { setting: 'stochasticConfig', reason: 'Weights must sum to 1.' },
  ];
  await act(async () => { window.dispatchEvent(new CustomEvent(APP_STATE_SAVED_EVENT, { detail: ['ui:something'] })); });
  expect(global.fetch).toHaveBeenCalledTimes(1); // view state only
  await act(async () => { window.dispatchEvent(new CustomEvent(APP_STATE_SAVED_EVENT, { detail: ['ragnarok:session:controls'] })); });
  expect(text('note')).toContain('branchOutages names L9.');
  expect(text('note')).not.toContain('Weights');
  await click(('section stochastic'));
  expect(onOpen).toHaveBeenCalledWith('stochastic');

  expect(text('banner')).toContain('2 settings');
  await click(('Later'));
  expect(text('banner')).toBe('');

  answer = [];
  await act(async () => { window.dispatchEvent(new Event(SESSION_MODEL_SAVED_EVENT)); });
  expect(text('note')).toBe('');
});
