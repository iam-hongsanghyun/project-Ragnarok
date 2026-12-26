import { beforeEach, describe, expect, jest, test } from '@jest/globals';
import {
  APP_STATE_LIVE_EVENT,
  APP_STATE_SHEET,
  armAppStateCapture,
  diffAppState,
  adoptProjectAppState,
  applyAppState,
  isProjectKey,
  restoreAtBoot,
  sameAppState,
  appStateValue,
  snapshotAppState,
  withoutAppStateSheet,
} from './appState';

const jsonResponse = (body: unknown, ok = true) => ({ ok, status: ok ? 200 : 500, json: async () => body }) as unknown as Response;

describe('app state (every setting travels with the project)', () => {
  beforeEach(() => {
    window.localStorage.clear();
  });

  test('project keys: settings, module and view state in; secrets, caches, learner progress out', () => {
    expect(isProjectKey('project_ragnarok_settings')).toBe(true);
    expect(isProjectKey('ragnarok:session:controls')).toBe(true);
    expect(isProjectKey('ragnarok:fe-plugins:configs')).toBe(true);
    expect(isProjectKey('ui:be-plugin-cfg:fuel')).toBe(true);
    expect(isProjectKey('ragnarok.screening.level')).toBe(true);
    expect(isProjectKey('pypsa.panelSizes.main')).toBe(true);
    expect(isProjectKey('ragnarok:secret:OPENAI')).toBe(false);
    expect(isProjectKey('ragnarok:config:bundle')).toBe(false);
    expect(isProjectKey('ragnarok:build-id')).toBe(false);
    expect(isProjectKey('ragnarok:training:progress')).toBe(false);
    expect(isProjectKey('ragnarok:tour:v1')).toBe(false);
    expect(isProjectKey('ragnarok:fe-plugins:installed')).toBe(true);
    expect(isProjectKey('ragnarok:fe-plugins:trusted')).toBe(false);
    expect(isProjectKey('project_ragnarok_settings:migrated_solver_auto')).toBe(false);
    expect(isProjectKey('some-other-app')).toBe(false);
  });

  test('apply makes the project set exact and leaves non-project keys alone', () => {
    window.localStorage.setItem('ui:old', 'x');
    window.localStorage.setItem('ragnarok:secret:KEY', 'sk');
    applyAppState({ 'project_ragnarok_settings': '{"currencyCode":"KRW"}', 'ui:new': '1' });
    expect(snapshotAppState()).toEqual({ 'project_ragnarok_settings': '{"currencyCode":"KRW"}', 'ui:new': '1' });
    expect(window.localStorage.getItem('ragnarok:secret:KEY')).toBe('sk');
    expect(sameAppState({ a: '1' }, { a: '1' })).toBe(true);
    expect(sameAppState({ a: '1' }, { a: '2' })).toBe(false);
  });

  test('installed plug-ins: a project that has them is exact, one saved before they travelled keeps the ones here', () => {
    const KEY = 'ragnarok:fe-plugins:installed';
    window.localStorage.setItem(KEY, '[{"id":"mine"}]');
    applyAppState({ 'ui:x': '1' });
    expect(window.localStorage.getItem(KEY)).toBe('[{"id":"mine"}]');
    applyAppState({ 'ui:x': '1', [KEY]: '[]', 'ragnarok:fe-plugins:trusted': '{"evil":"1"}' });
    expect(window.localStorage.getItem(KEY)).toBe('[]');
    expect(window.localStorage.getItem('ragnarok:fe-plugins:trusted')).toBeNull(); // a project cannot allow its own code
  });

  test('a value the browser cannot store is used and stays in the project', () => {
    const KEY = 'ragnarok:fe-plugins:installed';
    window.localStorage.setItem(KEY, 'old');
    const spy = jest.spyOn(Object.getPrototypeOf(window.localStorage) as Storage, 'setItem').mockImplementationOnce(() => { throw new Error('quota'); });
    applyAppState({ [KEY]: 'large' });
    spy.mockRestore();
    expect(appStateValue(KEY)).toBe('large');
    expect(diffAppState({ [KEY]: 'large' }, snapshotAppState())).toEqual({});
    applyAppState({ [KEY]: 'small' });
    expect(appStateValue(KEY)).toBe('small');
    expect(window.localStorage.getItem(KEY)).toBe('small');
  });

  test('a browser sends only the keys it changed (never clobbers another writer)', () => {
    expect(diffAppState({ a: '1', b: '2', c: '3' }, { a: '1', b: '20', d: '4' })).toEqual({ b: '20', c: null, d: '4' });
    expect(diffAppState({ a: '1' }, { a: '1' })).toEqual({});
  });

  test('the app-state sheet is not part of the editor model', () => {
    const model = { buses: [], [APP_STATE_SHEET]: [{ key: 'k', part: 0, value: 'v' }] };
    expect(withoutAppStateSheet(model)).toEqual({ buses: [] });
  });

  test('boot restores the project settings before render; a project without settings takes the browser ones', async () => {
    const fetchMock = jest.fn<() => Promise<Response>>().mockResolvedValue(jsonResponse({ state: { 'ui:x': 'project' } }));
    (global as any).fetch = fetchMock;
    window.localStorage.setItem('ui:x', 'browser');
    await restoreAtBoot();
    expect(window.localStorage.getItem('ui:x')).toBe('project');

    // too late: rendered already -> leave the browser alone
    window.localStorage.setItem('ui:x', 'browser');
    await restoreAtBoot(() => true);
    expect(window.localStorage.getItem('ui:x')).toBe('browser');
  });

  test('adopting a project with other settings applies them and reloads; equal settings do nothing', async () => {
    const reload = jest.fn();
    Object.defineProperty(window, 'location', { value: { ...window.location, reload }, writable: true });
    (global as any).fetch = jest.fn<() => Promise<Response>>().mockResolvedValue(jsonResponse({ state: { 'ui:x': 'other' } }));
    window.localStorage.setItem('ui:x', 'mine');
    expect(await adoptProjectAppState()).toBe(true);
    expect(window.localStorage.getItem('ui:x')).toBe('other');
    expect(reload).toHaveBeenCalledTimes(1);
    expect(await adoptProjectAppState()).toBe(false);
    expect(reload).toHaveBeenCalledTimes(1);
    // The app writes view state while it mounts: that is not a different project, so no reload (no loop).
    window.localStorage.setItem('ui:mount-written', 'x');
    expect(await adoptProjectAppState()).toBe(false);
    expect(reload).toHaveBeenCalledTimes(1);
    // An agent changes the project's settings: reload once.
    (global as any).fetch = jest.fn<() => Promise<Response>>().mockResolvedValue(jsonResponse({ state: { 'ui:x': 'agent' } }));
    expect(await adoptProjectAppState()).toBe(true);
    expect(reload).toHaveBeenCalledTimes(2);
  });

  test('after the reload that applied a project, the reloaded page does not reload again (no 2-3x loop)', async () => {
    window.sessionStorage.clear();
    const reload = jest.fn();
    Object.defineProperty(window, 'location', { value: { ...window.location, reload }, writable: true });
    const project = { 'ui:x': 'uploaded', 'project_ragnarok_settings': '{"currencyCode":"KRW"}' };
    (global as any).fetch = jest.fn<() => Promise<Response>>().mockResolvedValue(jsonResponse({ state: project }));
    window.localStorage.setItem('ui:x', 'before');
    expect(await adoptProjectAppState()).toBe(true);
    expect(reload).toHaveBeenCalledTimes(1);

    // The page reloads: module state is gone, and the app writes view state while it mounts before adopting.
    jest.resetModules();
    const fresh = await import('./appState');
    window.localStorage.setItem('ui:panel-size', '320');
    expect(await fresh.adoptProjectAppState()).toBe(false);
    expect(reload).toHaveBeenCalledTimes(1);
    expect(window.localStorage.getItem('ui:x')).toBe('uploaded');
    expect(window.localStorage.getItem('ui:panel-size')).toBe('320');

    // A later, real change to the project's settings still reloads once.
    (global as any).fetch = jest.fn<() => Promise<Response>>().mockResolvedValue(jsonResponse({ state: { ...project, 'ui:x': 'agent' } }));
    expect(await fresh.adoptProjectAppState()).toBe(true);
    expect(reload).toHaveBeenCalledTimes(2);
  });

  test('an agent change with reload: false takes the settings in and waits for the person; it never pushes old values', async () => {
    window.sessionStorage.clear();
    const reload = jest.fn();
    Object.defineProperty(window, 'location', { value: { ...window.location, reload }, writable: true });
    const fetchMock = jest.fn<() => Promise<Response>>().mockResolvedValue(jsonResponse({ state: { 'ui:x': 'agent' } }));
    (global as any).fetch = fetchMock;
    window.localStorage.setItem('ui:x', 'screen');
    expect(await adoptProjectAppState(undefined, { reload: false })).toBe(true);
    expect(reload).not.toHaveBeenCalled();
    expect(window.localStorage.getItem('ui:x')).toBe('agent');
    // The screen still writes its older value: nothing is pushed until the person reloads.
    const calls = fetchMock.mock.calls.length;
    window.localStorage.setItem('ui:x', 'screen');
    await new Promise((r) => setTimeout(r, 700));
    expect(fetchMock.mock.calls.length).toBe(calls);
  });

  test('an agent change of only chain settings is taken in by the open tab, without a reload', async () => {
    const reply = (state: object) => jest.fn<() => Promise<Response>>().mockResolvedValue(jsonResponse({ state }));
    armAppStateCapture({ 'ui:x': 'same' });
    window.localStorage.setItem('ui:x', 'same');
    const told: string[][] = [];
    window.addEventListener(APP_STATE_LIVE_EVENT, (e) => told.push((e as CustomEvent<string[]>).detail));
    (global as any).fetch = reply({ 'ui:x': 'same', 'ragnarok:chain:definition': '{}' });
    expect(await adoptProjectAppState(undefined, { reload: false })).toBe(false);
    expect(window.localStorage.getItem('ragnarok:chain:definition')).toBe('{}');
    (global as any).fetch = reply({ 'ui:x': 'agent', 'ragnarok:chain:definition': '[]' });
    expect(await adoptProjectAppState(undefined, { reload: false })).toBe(true); // another setting changed too
    expect(told).toEqual([['ragnarok:chain:definition']]);
  });

  test('the app\'s own reload is marked so the leave-site question lets it through', async () => {
    jest.resetModules();
    const reloadMod = await import('./reload');
    const reload = jest.fn();
    Object.defineProperty(window, 'location', { value: { ...window.location, reload }, writable: true });
    expect(reloadMod.isAppLeaving()).toBe(false);
    reloadMod.reloadPage();
    expect(reload).toHaveBeenCalledTimes(1);
    expect(reloadMod.isAppLeaving()).toBe(true);
  });
});
