/**
 * Writes the register of the screen from its folders (docs/screen-register.md).
 *
 * A folder with a `menu.tsx` is a function; its `offers.ts(x)`, when it has one, holds what other places may take or show of it,
 * and its `_*.css` are part of the global sheet. Nobody keeps a list:
 * `vite.config.ts` calls this before each build and when the development server starts, and `register.test.ts` fails when the written files are old.
 *
 *     node scripts/generate-register.mjs [--check]
 */
import { existsSync, readdirSync, readFileSync, writeFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const SRC = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', 'src');
const NOTE = 'Written by scripts/generate-register.mjs from the folders. Do not edit it.';

/** Every function folder below `src`, sorted. `app/` holds no function. */
function functionFolders(src) {
  const found = [];
  const walk = (folder) => {
    const entries = readdirSync(path.join(src, folder), { withFileTypes: true });
    if (folder && entries.some((e) => e.name === 'menu.tsx')) found.push(folder);
    for (const e of entries) if (e.isDirectory() && (folder || e.name !== 'app')) walk(folder ? `${folder}/${e.name}` : e.name);
  };
  walk('');
  return found.sort();
}

/** The name of a function in the table: its folder; with the folder above it when two functions have that name (`outages_generation`), as in the hook tree. */
function unitNames(folders) {
  const last = (f) => f.split('/').at(-1);
  const twice = (name) => folders.filter((f) => last(f) === name).length > 1;
  return new Map(folders.map((f) => [f, twice(last(f)) ? `${last(f)}_${f.split('/').at(-2)}` : last(f)]));
}

/** The global style sheets of the function folders: every `_*.css` of them. */
function styleSheets(src, folders) {
  const top = folders.filter((f) => !folders.some((o) => f.startsWith(`${o}/`)));
  return top.flatMap((f) => readdirSync(path.join(src, f), { recursive: true })
    .map((file) => `${f}/${String(file).replaceAll('\\', '/')}`)
    .filter((file) => /(^|\/)_[^/]+\.css$/.test(file))).sort();
}

/** The files as text, by their path below `src`. */
export function registerFiles(src = SRC) {
  const folders = functionFolders(src);
  const units = unitNames(folders);
  const offering = folders.filter((f) => existsSync(path.join(src, f, 'offers.ts')) || existsSync(path.join(src, f, 'offers.tsx')));
  const menus = folders.map((f, i) => `import { menu as m${i} } from '${f}/menu';`);
  const offers = offering.map((f) => `import * as ${units.get(f)} from '${f}/offers';`);
  return {
    'app/register/generated.ts': [
      `/** ${NOTE} */`,
      "import type { FunctionMenu } from 'app/shell/tabs/types';",
      ...menus,
      ...offers,
      '',
      '/** The menu entry of every function, by folder; `app/shell/tabs/registry.ts` puts them in the order of the menus. */',
      `export const MENUS: readonly FunctionMenu[] = [${folders.map((_, i) => `m${i}`).join(', ')}];`,
      '',
      '/** What each function offers, by its name in the table. */',
      `export const OFFERS = {\n${offering.map((f) => `  ${units.get(f)},\n`).join('')}};`,
      '',
    ].join('\n'),
    'app/register/generated.css': [`/* ${NOTE} */`, ...styleSheets(src, folders).map((f) => `@import "../../${f}";`), ''].join('\n'),
    'app/register/folders.json': `${JSON.stringify(Object.fromEntries(offering.map((f) => [units.get(f), f])), null, 2)}\n`,
  };
}

/** Write what is old; the paths that were. */
export function writeRegister(src = SRC, check = false) {
  const old = Object.entries(registerFiles(src)).filter(([file, text]) => {
    const at = path.join(src, file);
    return !existsSync(at) || readFileSync(at, 'utf-8').replace(/\r\n/g, '\n') !== text;
  });
  if (!check) for (const [file, text] of old) writeFileSync(path.join(src, file), text);
  return old.map(([file]) => file);
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const check = process.argv.includes('--check');
  const old = writeRegister(SRC, check);
  console.log(old.length ? `${check ? 'Out of date' : 'Written'}: ${old.join(', ')}` : 'The register is up to date.');
  process.exit(check && old.length ? 1 : 0);
}
