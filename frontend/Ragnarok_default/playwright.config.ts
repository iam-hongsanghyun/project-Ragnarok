import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { defineConfig } from '@playwright/test';

const REPO_ROOT = path.resolve(__dirname, '../..');
const PORT = 8199;
const BASE_URL = `http://127.0.0.1:${PORT}`;

function resolveTempDir(): string {
  if (process.env.RAGNAROK_E2E_TMPDIR) {
    return process.env.RAGNAROK_E2E_TMPDIR;
  }
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'ragnarok-e2e-'));
  process.env.RAGNAROK_E2E_TMPDIR = dir;
  return dir;
}

function resolvePythonCommand(): string {
  const candidates = [
    path.join(REPO_ROOT, '.venv-pypsa', 'Scripts', 'python.exe'),
    path.join(REPO_ROOT, '.venv-pypsa', 'bin', 'python'),
  ];
  for (const candidate of candidates) {
    if (fs.existsSync(candidate)) {
      return candidate.includes(' ') ? `"${candidate}"` : candidate;
    }
  }
  return process.platform === 'win32' ? 'python' : 'python3';
}

const tempRoot = resolveTempDir();
const tempDataDir = path.join(tempRoot, 'data');
const tempJournalDir = path.join(tempRoot, 'journal');
fs.mkdirSync(tempDataDir, { recursive: true });
fs.mkdirSync(tempJournalDir, { recursive: true });

const pythonCmd = resolvePythonCommand();

export default defineConfig({
  testDir: './e2e',
  fullyParallel: false,
  workers: 1,
  retries: process.env.CI ? 1 : 0,
  timeout: 60_000,
  expect: {
    timeout: 15_000,
  },
  reporter: process.env.CI ? [['list'], ['html', { open: 'never' }]] : [['list']],
  use: {
    baseURL: BASE_URL,
    channel: process.env.CI ? undefined : 'chrome',
    headless: true,
    acceptDownloads: true,
    viewport: { width: 1440, height: 900 },
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
  webServer: {
    command: `${pythonCmd} -m uvicorn backend.app.main:app --host 127.0.0.1 --port ${PORT}`,
    cwd: '../..',
    url: `${BASE_URL}/api/health`,
    reuseExistingServer: !process.env.CI,
    timeout: 60_000,
    env: {
      ...process.env,
      RAGNAROK_DATA_DIR: tempDataDir,
      RAGNAROK_JOURNAL_DIR: tempJournalDir,
      OMP_NUM_THREADS: '1',
    },
  },
});
