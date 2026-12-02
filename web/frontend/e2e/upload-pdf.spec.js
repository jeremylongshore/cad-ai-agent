// @ts-check
import { test, expect } from '@playwright/test';
import path from 'path';

const FIXTURES = path.resolve(import.meta.dirname, '..', '..', '..', 'tests', 'fixtures');

for (const filename of ['simple_geometry.pdf', 'structural_plan.pdf']) {
  test(`review the source page and imported geometry of ${filename}`, async ({ page }) => {
    await page.goto('/');
    await page.getByTestId('file-upload-input').setInputFiles(path.join(FIXTURES, 'test_pdfs', filename));

    await expect(page.getByRole('tab', { name: 'PDF page 1' })).toHaveAttribute('aria-selected', 'true');
    const source = page.getByRole('img', { name: 'Original PDF page 1' });
    await expect(source).toBeVisible();
    await expect.poll(() => source.evaluate((img) => img.naturalWidth)).toBeGreaterThan(0);
    await page.getByRole('tab', { name: 'Imported geometry' }).click();
    await expect(page.getByTestId('dxf-viewer')).toBeVisible();
    await page.getByRole('tab', { name: 'PDF page 1' }).click();
    await expect(source).toBeVisible();

    // Replacing the source must switch the panel back to the native DXF viewer.
    await page.locator('.workspace__upload-bar input[type=file]').setInputFiles(
      path.join(FIXTURES, 'revision', 'clean', 'master.dxf'),
    );
    await expect(page.getByRole('tab', { name: 'Original', exact: true })).toHaveAttribute('aria-selected', 'true');
    await expect(page.getByTestId('dxf-viewer')).toBeVisible();
    await expect(source).toHaveCount(0);
  });
}
