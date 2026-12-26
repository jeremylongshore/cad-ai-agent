// @ts-check
import { test, expect } from '@playwright/test';
import { signInAtDeployment } from './helpers/hosted-auth.js';

const isProduction = process.env.TARGET === 'production';
test.use(isProduction ? { trace: 'off', video: 'off', screenshot: 'off' } : {});

test.describe('Authentication Flow', () => {
  test('authenticated user sees workspace', async ({ page }) => {
    await page.goto('/');
    await expect(page.getByTestId('file-upload-input')).toBeAttached();
  });

  test.describe('Authentication across sessions', () => {
    test('sign-out availability follows the authentication mode', async ({ page }) => {
      await page.goto('/');
      await expect(page.getByTestId('file-upload-input')).toBeAttached();
      const signOut = page.getByRole('button', { name: 'Sign Out', exact: true });
      if (!isProduction) {
        await expect(signOut).toHaveCount(0);
        return;
      }
      await signOut.click();
      await expect(page.getByRole('button', { name: 'Sign in with Email' })).toBeVisible();
    });

    test('workspace access survives reload or hosted re-login', async ({ page, baseURL }) => {
      await page.goto('/');
      await expect(page.getByTestId('file-upload-input')).toBeAttached();
      if (isProduction) {
        await page.getByRole('button', { name: 'Sign Out', exact: true }).click();
        await signInAtDeployment(page, baseURL);
      } else {
        await page.reload();
      }
      await expect(page.getByTestId('file-upload-input')).toBeAttached();
    });

    test('a fresh browser context enters through the configured auth mode', async ({ browser, baseURL }) => {
      const context = await browser.newContext();
      try {
        const page = await context.newPage();
        await page.goto(baseURL);
        if (isProduction) {
          await expect(page.getByRole('button', { name: 'Sign in with Email' })).toBeVisible();
          await expect(page.getByTestId('file-upload-input')).toHaveCount(0);
        } else {
          await expect(page.getByTestId('file-upload-input')).toBeAttached();
        }
      } finally {
        await context.close();
      }
    });
  });
});
