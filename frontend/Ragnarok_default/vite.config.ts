import path from 'node:path';
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import tsconfigPaths from 'vite-tsconfig-paths';
import { writeRegister } from './scripts/generate-register.mjs';

/** Collect REACT_APP_* environment variables baked into the client bundle. */
function collectClientEnv(): Record<string, string> {
  const out: Record<string, string> = {};
  for (const [k, v] of Object.entries(process.env)) {
    if (k.startsWith('REACT_APP_') && typeof v === 'string') {
      out[k] = v;
    }
  }
  return out;
}

export default defineConfig(() => {
  const clientEnv = collectClientEnv();
  return {
    // The register of the functions is written from the folders before anything reads it.
    plugins: [{ name: 'screen-register', buildStart: () => { writeRegister(); } }, react(), tsconfigPaths()],
    envPrefix: ['VITE_', 'REACT_APP_'],
    resolve: {
      alias: {
        // Use ExcelJS's pre-bundled browser build so Vite needs no Node stream/Buffer polyfills.
        exceljs: path.resolve(__dirname, 'node_modules/exceljs/dist/exceljs.min.js'),
      },
    },
    define: {
      'process.env': JSON.stringify({
        NODE_ENV: process.env.NODE_ENV ?? 'production',
        ...clientEnv,
      }),
    },
    server: {
      host: 'localhost',
      port: 3000,
      strictPort: false,
      proxy: {
        '/api': {
          target: 'http://127.0.0.1:8000',
          changeOrigin: true,
        },
      },
    },
    build: {
      outDir: 'build',
      emptyOutDir: true,
      sourcemap: process.env.GENERATE_SOURCEMAP !== 'false',
    },
  };
});
