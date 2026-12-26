import { defineConfig } from '@playwright/test';
import config from './playwright.config.js';

if (process.env.TARGET !== 'workstation') {
  throw new Error('Use TARGET=workstation with the local compose.bim.yaml stack.');
}

export default defineConfig({ ...config, testDir: './bim-e2e' });
