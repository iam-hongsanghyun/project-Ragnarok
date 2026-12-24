import { beforeEach, expect, test } from '@jest/globals';
import { createHash } from 'crypto';
import { loadPluginModule } from './runtime';
import { isTrusted, sha256, trustPlugin, trustPluginsInstalledHere } from './trust';
import { INSTALLED_KEY, TRUST_KEY } from 'app/project_settings/logic/pluginKeys';
import type { InstalledPlugin } from './types';

const plugin = (code: string): InstalledPlugin => ({
  id: 'demo', name: 'Demo', manifest: { id: 'demo' }, files: { 'module.json': '{"id":"demo"}', 'index.js': code },
});

beforeEach(() => window.localStorage.clear());

test('sha256 equals the standard hash at every padding length', () => {
  for (const n of [0, 1, 55, 56, 63, 64, 65, 1000]) {
    const text = '\ud55cé'.repeat(n).slice(0, n);
    expect(sha256(text)).toBe(createHash('sha256').update(text, 'utf8').digest('hex'));
    expect(sha256('a'.repeat(n))).toBe(createHash('sha256').update('a'.repeat(n)).digest('hex'));
  }
});

test('code runs only after the person allowed exactly that code', () => {
  const first = plugin('module.exports = { analyze: () => 1 };');
  expect(() => loadPluginModule(first)).toThrow('not allowed');
  expect(trustPlugin(first)).toBe(true);
  expect(typeof loadPluginModule(first).analyze).toBe('function');
  expect(isTrusted(plugin('module.exports = { analyze: () => 2 };'))).toBe(false);
});

test('plug-ins installed here before stay allowed; later ones do not slip in', () => {
  const old = plugin('module.exports = {};');
  window.localStorage.setItem(INSTALLED_KEY, JSON.stringify([old]));
  trustPluginsInstalledHere();
  expect(isTrusted(old)).toBe(true);
  const other = { ...plugin('x'), id: 'other' };
  window.localStorage.setItem(INSTALLED_KEY, JSON.stringify([old, other]));
  trustPluginsInstalledHere();
  expect(isTrusted(other)).toBe(false);
  expect(window.localStorage.getItem(TRUST_KEY)).not.toBeNull();
});
