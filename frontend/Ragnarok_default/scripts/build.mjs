#!/usr/bin/env node
/**
 * Windows-portable production build (Vite).
 *
 * Computes REACT_APP_BUILD_ID in Node and invokes `vite build` so `npm run build`
 * works identically on macOS, Linux and Windows.
 */
import { spawnSync } from 'node:child_process';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const pkg = JSON.parse(readFileSync(path.join(root, 'package.json'), 'utf-8'));
const buildId = `v${pkg.version}-${Math.floor(Date.now() / 1000)}`;
const viteBin = path.join(root, 'node_modules', 'vite', 'bin', 'vite.js');

const result = spawnSync(
  process.execPath,
  [viteBin, 'build'],
  {
    cwd: root,
    stdio: 'inherit',
    env: { ...process.env, REACT_APP_BUILD_ID: buildId },
  },
);
process.exit(result.status ?? 1);
