/** Functions take their session and the store of their settings from `app/place/session.ts`, so that a page works on a case of a Flow without knowing it. */
import { readdirSync, readFileSync } from 'fs';
import { join, relative } from 'path';
import { describe, expect, it, jest } from '@jest/globals';

const SRC = join(__dirname, '..', '..');
const files = (dir: string): string[] => readdirSync(dir, { withFileTypes: true }).flatMap((e) => (e.isDirectory() ? files(join(dir, e.name)) : /\.tsx?$/.test(e.name) && !/\.test\.tsx?$/.test(e.name) ? [join(dir, e.name)] : []));
const code = (file: string) => readFileSync(file, 'utf-8').replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '');
/** `app/` is the shared layer; what stands beside it is a function, but for the start of the app. */
const functions = files(SRC).map((f) => relative(SRC, f).replace(/\\/g, '/')).filter((f) => f.includes('/') && !f.startsWith('app/'));

const FORBIDDEN: [string, RegExp][] = [
  ['the session of the app, not of the place', /\bDEFAULT_SESSION_ID\b/],
  ['a session written out', /session(_?id)?['"]?\s*[:=]\s*['"]default['"]|session_id=default/i],
  ['a session read from the address', /\.get\(['"]session['"]\)/],
  ['the store of the browser', /\b(localStorage|sessionStorage)\s*[.[]/],
  ['the database of the browser', /\bindexedDB\b/],
  ['a request past fetch', /\b(XMLHttpRequest|sendBeacon|new EventSource|new WebSocket)\b/],
];

describe('the place of a page', () => {
  it('is the only way of a function to a session and to stored settings', () => {
    expect(functions.length).toBeGreaterThan(100);
    const found = functions.flatMap((f) => FORBIDDEN.filter(([, pattern]) => pattern.test(code(join(SRC, f)))).map(([what]) => `${f}: ${what}`));
    expect(found).toEqual([]);
  });

  it('knows the edits that a page holds until its own Save is pressed', () => {
    const holds = (text: string) => /(!changed\}|\{changed(\.length > 0)? && <button)/.test(text);
    const silent = files(SRC).filter((f) => { const text = code(f); return holds(text) && !/usePlaceDraft\(|from '\.\.?\/(sections\/)?(useTable|Parts)'/.test(text); });
    expect(silent.map((f) => relative(SRC, f))).toEqual([]);
  });

  it('is the copy in the frame of a case: stores of its own, and every request names it', async () => {
    window.localStorage.setItem('ui:x', '"project"');
    window.localStorage.setItem('ragnarok:secret:cds', 'key');
    const ofTheProject = window.localStorage;
    // the test browser has no Headers
    class Headers extends Map<string, string> { constructor(init?: Record<string, string>) { super(Object.entries(init ?? {})); } }
    Object.assign(globalThis, { Headers });
    const asked: [string, string | null][] = [];
    window.fetch = (async (url: string, init?: RequestInit) => {
      asked.push([url, (init?.headers as unknown as Map<string, string> | undefined)?.get('X-Ragnarok-Session') ?? null]);
      return { status: 200, ok: true };
    }) as unknown as typeof fetch;
    window.history.pushState({}, '', '/?session=flowcase-1&function=policy/limits');
    await jest.isolateModulesAsync(async () => {
      const { placeStorage, PLACE_SESSION, IN_CASE } = await import('./session');
      await import('./frame');
      expect([PLACE_SESSION, IN_CASE]).toEqual(['flowcase-1', true]);
      expect(placeStorage().getItem('ui:x')).toBeNull();
      expect(placeStorage().getItem('ragnarok:secret:cds')).toBe('key');
      placeStorage().setItem('ui:x', '"case"');
      expect(ofTheProject.getItem('ui:x')).toBe('"project"');
      await window.fetch('/api/session/sheet/buses', { method: 'PATCH', headers: { 'Content-Type': 'application/json' } });
      await window.fetch('/elsewhere.json');
      expect(asked).toEqual([['/api/session/sheet/buses', 'flowcase-1'], ['/elsewhere.json', null]]);
    });
  });
});
