import { execFileSync } from 'node:child_process';
import path from 'node:path';
import { expect, it, jest } from '@jest/globals';
import { FUNCTIONS } from 'app/shell/tabs/registry';

it('is what the folders say', () => {
  // Out of date: run `node scripts/generate-register.mjs`.
  const script = path.resolve(__dirname, '../../../scripts/generate-register.mjs');
  expect(execFileSync(process.execPath, [script, '--check'], { encoding: 'utf-8' })).toContain('up to date');
});

jest.mock('app/charts/echarts/useEChart', () => ({ useEChart: () => ({ current: null }) }));
it('gives each function of a part a place of its own, so the order is the one the functions state', () => {
  const places = FUNCTIONS.map((f) => `${f.folder.split('/').slice(0, -1).join('/')} ${f.order}`);
  const twice = places.filter((p, i) => places.indexOf(p) !== i);
  // Training, Plugins and Settings stand alone, in the order of `parts.ts`.
  expect(twice.filter((p) => !p.startsWith(' '))).toEqual([]);
  expect(FUNCTIONS.map((f) => f.id).slice(0, 3)).toEqual(['model/files', 'file/log', 'model/build']);
  expect(FUNCTIONS.map((f) => f.id).slice(-3)).toEqual(['training', 'plugins', 'settings']);
});
