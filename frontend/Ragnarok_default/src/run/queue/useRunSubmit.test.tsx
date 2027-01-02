/** A dry run says what is missing in words, whether the check reports it or refuses it. */
import React, { act } from 'react';
import { afterEach, expect, it, jest } from '@jest/globals';
import { mount, type Mounted } from 'app/testing/dom';
import { useRunSubmit, type RunSubmit } from './useRunSubmit';

const mockShown: string[] = [];
jest.mock('app/components/Toast', () => ({ useToast: () => ({ showToast: (text: string) => { mockShown.push(text); } }) }));
jest.mock('app/session/api/session', () => ({ DEFAULT_SESSION_ID: 'default', putStaticModel: async () => undefined }));
jest.mock('app/project_settings/logic/appState', () => ({ flushAppState: async () => undefined, APP_STATE_LIVE_EVENT: 'x' }));
jest.mock('app/run_settings/logic/buildRunPayload', () => ({ buildRunPayload: () => ({ scenario: {}, options: {} }) }));

const realFetch = global.fetch;
let mounted: Mounted | null = null;
afterEach(async () => { await mounted?.unmount(); mounted = null; global.fetch = realFetch; mockShown.length = 0; });

it.each([
  [{ ok: true, json: async () => ({ valid: false, errors: ['Make a site first (Market > Procurement > Site).', 'The reserve is not given.'] }) }, 'Validation failed: Make a site first (Market > Procurement > Site). The reserve is not given.'],
  [{ ok: false, status: 400, json: async () => ({ detail: 'The margin is not given.' }) }, 'The margin is not given.'],
])('names what is missing', async (answer, said) => {
  global.fetch = (async () => answer) as never;
  let submit!: RunSubmit;
  const statuses: string[] = [];
  const args = {
    workingModel: { model: { generators: [] }, setModel: () => undefined, modelPushRef: { current: Promise.resolve(true) }, prepareModelForBackend: (m: unknown) => m },
    runControls: { snapshotStart: 0, snapshotEnd: 4, constraints: [], customDsl: '', captureChoice: () => ({ preset: {}, advancedSolve: {} }), applyChoice: () => undefined },
    scenarios: { scenarioCatalog: { scenarios: [] }, activeScenario: null, filename: 'x' }, shownRun: { setValidateResult: () => undefined }, runQueue: {}, settings: {},
    setStatus: (s: string) => { statuses.push(s); }, closeRunBox: () => undefined, onCompaniesStarted: () => undefined, onFlowStarted: () => undefined,
  };
  function Host() { submit = useRunSubmit(args as never); return null; }
  mounted = await mount(<Host />);
  await act(async () => { await submit.handleRunModel({ solve: 'grid', with: [], way: 'queue', blocks: {}, forceLp: false, dryRun: true }); });
  expect(mockShown).toEqual([said]);
  expect(statuses[statuses.length - 1]).toBe(said);
});
