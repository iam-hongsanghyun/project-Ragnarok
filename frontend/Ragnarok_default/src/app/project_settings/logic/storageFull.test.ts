/** A browser whose storage is full: what the person changes is used, reaches the project and is never lost silently. */
import { afterEach, beforeEach, expect, jest, test } from '@jest/globals';

const PROTO = Object.getPrototypeOf(window.localStorage) as Storage;
const native = { setItem: PROTO.setItem, removeItem: PROTO.removeItem, getItem: PROTO.getItem };
const SETTINGS = 'project_ragnarok_settings';
let full = false;
function limited(this: Storage, key: string, value: string) {
  if (full) throw new DOMException('full', 'QuotaExceededError');
  native.setItem.call(this, key, value);
}
let server: Record<string, string> | null = {};
let reachable = true;
let told: string[] = [];
const listen = (event: Event) => { told.push((event as CustomEvent<string>).detail); };
const realFetch = global.fetch;

beforeEach(() => {
  jest.useFakeTimers();
  jest.resetModules();
  full = false; reachable = true; told = []; server = { [SETTINGS]: 'old' };
  Object.assign(PROTO, native, { setItem: limited });
  window.localStorage.clear();
  global.fetch = jest.fn(async (_url: unknown, init?: RequestInit) => {
    if (!reachable) throw new Error('unreachable');
    if (init?.method === 'PUT') {
      if (server === null) return { ok: false, status: 404, json: async () => ({}) };
      for (const [k, v] of Object.entries(JSON.parse(String(init.body)).state as Record<string, string | null>)) {
        if (v === null) delete server[k]; else server[k] = v;
      }
    }
    return { ok: true, status: 200, json: async () => ({ state: server }) };
  }) as unknown as typeof fetch;
  window.addEventListener('ragnarok:storage-error', listen);
});
afterEach(() => {
  window.removeEventListener('ragnarok:storage-error', listen);
  Object.assign(PROTO, native);
  global.fetch = realFetch;
  jest.useRealTimers();
});

const settle = async (ms = 1000) => {
  jest.advanceTimersByTime(ms);
  for (let i = 0; i < 20; i += 1) await Promise.resolve();
};

test('a setting the browser refuses is used, reaches the project, survives a reload, and the person is told once', async () => {
  const app = await import('./appState');
  await app.restoreAtBoot();
  full = true;
  window.localStorage.setItem(SETTINGS, 'new');
  window.localStorage.setItem('ui:other', '1');
  expect(window.localStorage.getItem(SETTINGS)).toBe('new');
  await settle();
  expect(server).toEqual({ [SETTINGS]: 'new', 'ui:other': '1' });
  expect(told).toHaveLength(1);
  expect(told[0]).toMatch(/full.*project/i);

  jest.resetModules(); // the page is loaded again, the storage is still full
  Object.assign(PROTO, native, { setItem: limited });
  const again = await import('./appState');
  await again.restoreAtBoot();
  expect(window.localStorage.getItem(SETTINGS)).toBe('new');
  window.localStorage.removeItem('ui:other');
  await settle();
  expect(server).toEqual({ [SETTINGS]: 'new' });
});

test('without a project, or with the project out of reach, the person is told that it is not saved', async () => {
  server = null;
  const app = await import('./appState');
  await app.restoreAtBoot();
  full = true;
  window.localStorage.setItem(SETTINGS, 'new');
  await settle();
  expect(window.localStorage.getItem(SETTINGS)).toBe('new');
  expect(told).toHaveLength(1);
  expect(told[0]).toMatch(/until this page is closed/);

  server = {}; // a project without settings of its own is loaded: it takes the current ones
  await app.adoptProjectAppState();
  await settle();
  expect(server[SETTINGS]).toBe('new');

  reachable = false;
  window.localStorage.setItem(SETTINGS, 'newer');
  await settle();
  expect(told[told.length - 1]).toMatch(/until this page is closed/);
  reachable = true; // sent again without another change
  await settle(60_000);
  expect(server[SETTINGS]).toBe('newer');
});

test('an API key the browser refuses works until the page is closed, is never sent to the project, and is told', async () => {
  const app = await import('./appState');
  await app.restoreAtBoot();
  full = true;
  window.localStorage.setItem('ragnarok:secret:KEY', 'sk');
  expect(window.localStorage.getItem('ragnarok:secret:KEY')).toBe('sk');
  await settle();
  expect(server).toEqual({ [SETTINGS]: 'old' });
  expect(app.snapshotAppState()).toEqual({ [SETTINGS]: 'old' });
  expect(told).toHaveLength(1);
  expect(told[0]).toMatch(/until this page is closed/);
  expect(() => window.localStorage.setItem('ragnarok:config:bundle', 'x')).toThrow(); // a cache: nothing of the person's
  expect(told).toHaveLength(1);
  expect(() => window.localStorage.setItem('other-app', 'x')).toThrow();
});
