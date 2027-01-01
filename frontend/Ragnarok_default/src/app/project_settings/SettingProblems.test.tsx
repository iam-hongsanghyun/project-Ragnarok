import React from 'react';
import { afterEach, beforeEach, expect, jest, test } from '@jest/globals';
import { act } from 'react';
import { SESSION_MODEL_SAVED_EVENT } from 'app/session/api/session';
import { mount, type Mounted } from 'app/testing/dom';
import { SettingProblemsNote } from './SettingProblems';
import { APP_STATE_SAVED_EVENT } from './logic/appState';
import { useSettingProblemsSync } from './useSettingProblems';

let answer: { setting: string; reason: string }[] = [];
let mounted: Mounted | null = null;
const realFetch = global.fetch;

function App() {
  useSettingProblemsSync();
  return (
    <>
      {['sclopf', 'scenarios', 'procurementSite'].map((id) => <div key={id} data-testid={id}><SettingProblemsNote section={id} /></div>)}
    </>
  );
}

beforeEach(() => {
  answer = [];
  global.fetch = jest.fn(async () => ({ ok: true, json: async () => ({ problems: answer }) })) as unknown as typeof fetch;
});
afterEach(async () => { await mounted?.unmount(); mounted = null; global.fetch = realFetch; });

const text = (id: string) => mounted!.container.querySelector(`[data-testid=${id}]`)!.textContent ?? '';

test('a reason appears on the page of its setting after it was saved, on no other page, and goes when it is put right', async () => {
  mounted = await mount(<App />);
  expect(global.fetch).toHaveBeenCalledTimes(1);
  expect(mounted.container.textContent).toBe('');

  answer = [
    { setting: 'securityConstrainedConfig', reason: 'branchOutages names L9.' },
    { setting: 'procurementConfig', reason: 'Make a site first.' },
  ];
  await act(async () => { window.dispatchEvent(new CustomEvent(APP_STATE_SAVED_EVENT, { detail: ['ui:something'] })); });
  expect(global.fetch).toHaveBeenCalledTimes(1); // view state only
  await act(async () => { window.dispatchEvent(new CustomEvent(APP_STATE_SAVED_EVENT, { detail: ['ragnarok:session:controls'] })); });
  expect(text('sclopf')).toBe('Not ready for a run. branchOutages names L9.');
  expect(text('procurementSite')).toBe('Not ready for a run. Make a site first.');
  expect(text('scenarios')).toBe('');

  answer = [];
  await act(async () => { window.dispatchEvent(new Event(SESSION_MODEL_SAVED_EVENT)); });
  expect(mounted.container.textContent).toBe('');
});
