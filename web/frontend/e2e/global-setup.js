// @ts-check
import { chromium, expect } from '@playwright/test';
import { execSync } from 'child_process';
import fs from 'fs';
import path from 'path';
import { signInAtDeployment } from './helpers/hosted-auth.js';

const STORAGE_STATE_PATH = path.join(import.meta.dirname, '..', 'test-results', '.auth-state.json');

export default async function globalSetup(config) {
  const projectRoot = path.resolve(import.meta.dirname, '..', '..', '..');

  // Download sourced DXF fixtures if not already present (idempotent)
  const sourcedScript = path.join(projectRoot, 'scripts', 'download_sourced_fixtures.sh');
  const e2eScript = path.join(projectRoot, 'scripts', 'download_e2e_fixtures.sh');

  for (const script of [sourcedScript, e2eScript]) {
    if (fs.existsSync(script)) {
      try {
        execSync(`bash "${script}"`, { cwd: projectRoot, timeout: 120_000, stdio: 'pipe' });
      } catch (e) {
        console.warn(`Fixture download script failed (non-fatal): ${e.message}`);
      }
    }
  }

  // Ensure test-results directory exists for storage state
  fs.mkdirSync(path.dirname(STORAGE_STATE_PATH), { recursive: true });

  const baseURL = config.projects[0].use.baseURL;
  const browser = await chromium.launch();
  try {
    const context = await browser.newContext();
    const page = await context.newPage();
    await page.goto(baseURL);
    if (process.env.TARGET === 'production') {
      await signInAtDeployment(page, baseURL);
    }
    await expect(page.getByTestId('file-upload-input')).toBeAttached({ timeout: 30_000 });
    await context.storageState({ path: STORAGE_STATE_PATH, indexedDB: true });
  } finally {
    await browser.close();
  }
}

export { STORAGE_STATE_PATH };
