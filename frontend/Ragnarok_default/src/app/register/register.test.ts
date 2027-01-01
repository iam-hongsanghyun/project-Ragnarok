import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { expect, it, jest } from '@jest/globals';
import { FUNCTIONS } from 'app/shell/tabs/registry';
import { OFFERS } from './generated';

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

/**
 * The rule (docs/screen-register.md): no file imports the folder of another function, and outside the functions only the generated register does.
 * Types count, and so does a style sheet. A test may set up what it needs of another function.
 */
it('is the only way from one function to another', () => {
  const src = path.resolve(process.cwd(), 'src');
  const files = (fs.readdirSync(src, { recursive: true }) as string[]).map((f) => f.replaceAll('\\', '/'));
  const functions = files.filter((f) => f.endsWith('/menu.tsx') && !f.startsWith('app/')).map((f) => path.posix.dirname(f));
  const ownerOf = (file: string) => functions.find((fn) => file.startsWith(`${fn}/`)) ?? '';
  const importsOf = (file: string): string[] => {
    const text = fs.readFileSync(path.join(src, file), 'utf8');
    return Array.from(text.matchAll(/(?:\bfrom|\bimport|\brequire)\s*\(?\s*['"]([^'"\n]+)['"]/g), (m) => m[1])
      .map((at) => (at.startsWith('.') ? path.posix.join(path.posix.dirname(file), at) : at));
  };
  expect(importsOf('app/register/generated.ts').map(ownerOf)).toContain('market/policy/carbon');

  const direct = files
    .filter((f) => /\.(tsx?|css)$/.test(f) && !/\.test\.|(^|\/)__fixtures__\/|^app\/(testing|register\/generated)/.test(f))
    .flatMap((file) => importsOf(file).filter((at) => ownerOf(`${at}/`) && ownerOf(`${at}/`) !== ownerOf(file)).map((at) => `${file} -> ${at}`));
  expect(direct).toEqual([]);
});

it('has no name that nobody takes', () => {
  const src = path.resolve(process.cwd(), 'src');
  const text = (fs.readdirSync(src, { recursive: true }) as string[]).filter((f) => /\.tsx?$/.test(f) && !/\.test\./.test(f))
    .map((f) => fs.readFileSync(path.join(src, f), 'utf8')).join('\n');
  const names = Object.entries(OFFERS).flatMap(([unit, offers]) => Object.keys(offers).map((what) => `${unit}.${what}`));
  const unused = names.filter((name) => !text.includes(`'${name}'`) && !text.includes(`allOf('${name.split('.')[1]}')`));
  expect(unused).toEqual([]);
});
