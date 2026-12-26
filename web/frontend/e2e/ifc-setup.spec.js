import { expect, test } from '@playwright/test';
import path from 'node:path';

test('the standard workstation explains how to enable IFC', { tag: '@seeded-workstation' }, async ({ page }) => {
  await page.goto('/');
  await page.getByRole('button', { name: 'Review IFC models' }).click();
  const dialog = page.getByRole('dialog', { name: 'IFC coordination' });
  const beam = path.resolve(import.meta.dirname, '../../../src/cad_dxf_agent/bim/examples/beam.ifc');
  await dialog.getByLabel('Reference IFC').setInputFiles(beam);
  const response = page.waitForResponse(r => r.url().endsWith('/api/ifc/inventory'));
  await dialog.getByRole('button', { name: 'Inspect reference inventory' }).click();
  expect((await response).status()).toBe(503);
  await expect(dialog.getByRole('alert')).toContainText('compose.bim.yaml');
  await expect(dialog.getByRole('button', { name: 'Download inventory' })).toHaveCount(0);
  await dialog.getByRole('button', { name: 'Close', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Open example office plan' })).toBeEnabled();
});
