// @ts-check
import { defineConfig } from '@playwright/test';
import path from 'path';
import fs from 'fs';

// Load .env.test for E2E credentials (gitignored) — simple parser, no dep needed
const envTestPath = path.join(import.meta.dirname, '.env.test');
if (fs.existsSync(envTestPath)) {
  for (const line of fs.readFileSync(envTestPath, 'utf-8').split('\n')) {
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith('#')) continue;
    const eqIdx = trimmed.indexOf('=');
    if (eqIdx > 0) {
      const key = trimmed.slice(0, eqIdx).trim();
      const val = trimmed.slice(eqIdx + 1).trim();
      if (!process.env[key]) process.env[key] = val;
    }
  }
}

const PROJECT_ROOT = path.resolve(import.meta.dirname, '..', '..');

// TARGET=production tests the real deployed app
// TARGET=local (default) tests against local dev servers
const TARGET = process.env.TARGET || 'local';
const isProduction = TARGET === 'production';
const isWorkstation = TARGET === 'workstation';

// REALWORLD=1 uses real Gemini instead of mock provider for local backend
const useRealGemini = !!process.env.REALWORLD;

function deploymentOrigin() {
  let url;
  try {
    url = new URL(process.env.E2E_BASE_URL || '');
  } catch {
    throw new Error('Set E2E_BASE_URL to the HTTPS origin of your deployment.');
  }
  if (url.protocol !== 'https:' || url.username || url.password || url.pathname !== '/' || url.search || url.hash) {
    throw new Error('E2E_BASE_URL must be an HTTPS origin without credentials, a path, query or fragment.');
  }
  return url.origin;
}
const LOCAL_URL = isWorkstation
  ? `http://127.0.0.1:${process.env.CAD_BROWSER_PORT || 3000}`
  : 'http://localhost:3000';

const AUTH_STATE_PATH = path.join(import.meta.dirname, 'test-results', '.auth-state.json');

// Backend LLM provider — real Gemini for realworld/canary tests, mock for regular E2E
const llmProvider = useRealGemini ? 'gemini' : 'mock';

// Realworld tests need longer timeouts (Gemini cold start + LLM reasoning)
const testTimeout = useRealGemini ? 120_000 : 90_000;

export default defineConfig({
  testDir: './e2e',
  fullyParallel: false,
  forbidOnly: !!process.env.CI,
  retries: 1,
  workers: 1,
  timeout: testTimeout,

  globalSetup: isWorkstation ? undefined : './e2e/global-setup.js',

  reporter: [
    ['list'],
    ['html', { open: 'never' }],
  ],

  use: {
    baseURL: isProduction ? deploymentOrigin() : LOCAL_URL,
    storageState: isWorkstation ? undefined : AUTH_STATE_PATH,
    trace: 'on',
    screenshot: 'on',
    video: 'retain-on-failure',
    ...(process.env.PWDEBUG ? { launchOptions: { slowMo: 300 } } : {}),
  },

  projects: [
    {
      name: 'chromium',
      use: { browserName: 'chromium' },
    },
  ],

  outputDir: './test-results',

  // Compose and hosted targets already have running servers.
  ...(isProduction || isWorkstation ? {} : {
    webServer: [
      {
        command: [
          'CAD_WEB_DEV_MODE=1',
          'OTEL_ENABLED=1',
          'OTEL_EXPORTER=console',
          `CAD_LLM_PROVIDER=${llmProvider}`,
          ...(useRealGemini ? ['CAD_GCP_PROJECT=cad-dxf-agent'] : []),
          `${PROJECT_ROOT}/.venv/bin/python -m uvicorn web.backend.main:app --port 8322`,
        ].join(' '),
        port: 8322,
        cwd: PROJECT_ROOT,
        reuseExistingServer: !process.env.CI,
        timeout: useRealGemini ? 60_000 : 30_000,
        stdout: 'pipe',
        stderr: 'pipe',
      },
      {
        command: 'VITE_DEV_AUTH=1 npm run dev',
        port: 3000,
        reuseExistingServer: !process.env.CI,
        timeout: 30_000,
      },
    ],
  }),
});
