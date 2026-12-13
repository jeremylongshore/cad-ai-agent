// @ts-check
import { test, expect } from '@playwright/test';
import path from 'path';

const FIXTURES = path.resolve(import.meta.dirname, '..', '..', '..', 'tests', 'fixtures');

for (const filename of ['simple_geometry.pdf', 'structural_plan.pdf']) {
  test(`review the source page and imported geometry of ${filename}`, async ({ page }) => {
    await page.goto('/');
    await page.getByTestId('file-upload-input').setInputFiles(path.join(FIXTURES, 'test_pdfs', filename));

    await expect(page.getByRole('tab', { name: 'Source PDF' })).toHaveAttribute('aria-selected', 'true');
    const source = page.getByRole('img', { name: 'Original PDF page 1' });
    await expect(source).toBeVisible();
    await expect.poll(() => source.locator('image').evaluate(async el => { const img = new Image(); img.src = el.getAttribute('href'); await img.decode(); return img.naturalWidth; })).toBeGreaterThan(0);
    await page.getByRole('tab', { name: 'Imported geometry' }).click();
    await expect(page.getByTestId('dxf-viewer')).toBeVisible();
    await page.getByRole('tab', { name: 'Source PDF' }).click();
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

test('calibrate a revised PDF sheet and hand off a verified length', { tag: '@seeded-workstation' }, async ({ page }, info) => {
  const slab = path.resolve(FIXTURES, '../../src/cad_dxf_agent/examples/slab');
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.goto('/');
  await page.getByTestId('file-upload-input').setInputFiles(path.join(slab, 'addendum.pdf'));
  const panel = page.getByLabel('PDF source', { exact: true });
  await expect(panel.getByLabel('PDF page number')).toHaveValue('1');
  await page.route('**/api/pdf/page?**', route => route.fulfill({ status: 503, json: { detail: 'Page rendering interrupted.' } }), { times: 1 });
  await panel.getByRole('button', { name: 'Next page' }).click();
  await expect(panel.getByRole('alert')).toHaveText('Page rendering interrupted.');
  await expect(panel.getByRole('img')).toHaveCount(0);
  await panel.getByRole('button', { name: 'Retry page' }).click();
  const sheet = panel.getByRole('img', { name: 'Original PDF page 2 drawing preview' });
  await expect(sheet).toBeVisible();
  await expect(panel.getByRole('button', { name: 'Measure length' })).toBeDisabled();
  const add = async (x, y) => {
    await panel.getByLabel('Page X').fill(String(x));
    await panel.getByLabel('Page Y').fill(String(y));
    await panel.getByRole('button', { name: 'Add point' }).click();
  };
  await panel.getByRole('button', { name: 'Calibrate viewport' }).click();
  await add(80, 80); await add(320, 300); await add(100, 94); await add(300, 94);
  await panel.getByLabel('Known distance').fill('40');
  await panel.getByRole('button', { name: 'Confirm scale' }).click();
  await expect(panel.getByText('1 calibrated viewport on this page')).toBeVisible();
  const download = async (button, name) => {
    const pending = page.waitForEvent('download');
    await panel.getByRole('button', { name: button }).click();
    const target = info.outputPath(name);
    await (await pending).saveAs(target);
    await info.attach(name, { path: target, contentType: 'application/json' });
    return target;
  };
  const scale = await download('Save calibration', 'pdf-ruler-calibration.json');
  await panel.getByRole('button', { name: 'Previous page' }).click();
  await expect(panel.getByRole('button', { name: 'Measure length' })).toBeDisabled();
  await panel.getByRole('button', { name: 'Next page' }).click();
  await panel.getByRole('button', { name: 'Measure length' }).click();
  await page.getByTitle('Rotate right 90°').click();
  await page.setViewportSize({ width: 1100, height: 900 });
  await panel.getByRole('button', { name: 'View actual size' }).click();
  const screen = await sheet.locator('g').evaluate(g => {
    const point = new DOMPoint(100, 120).matrixTransform(g.getScreenCTM());
    return { x: point.x, y: point.y };
  });
  await page.mouse.click(screen.x, screen.y);
  const marker = sheet.locator('circle');
  await expect(marker).toHaveCount(1);
  expect(Math.abs(Number(await marker.getAttribute('cx')) - 100)).toBeLessThan(2);
  expect(Math.abs(Number(await marker.getAttribute('cy')) - 120)).toBeLessThan(2);
  await panel.getByRole('button', { name: 'Undo point' }).click();
  await panel.getByRole('button', { name: 'Fit page' }).click();
  await page.getByTitle('Rotate left 90°').click();
  await add(100, 120); await add(100, 280);
  await panel.getByRole('button', { name: 'Calculate length' }).click();
  await expect(panel.getByText('32 ft', { exact: true })).toBeVisible();
  await download('Save measurement', 'pdf-ruler-length.json');
  const screenshot = info.outputPath('measured-slab-depth.png');
  await page.screenshot({ path: screenshot });
  await info.attach('measured-slab-depth', { path: screenshot, contentType: 'image/png' });
  await panel.locator('summary').filter({hasText: '1 calibrated viewport'}).click();
  await panel.getByRole('button', { name: 'Remove viewport' }).click();
  await expect(panel.getByRole('button', { name: 'Measure length' })).toBeDisabled();

  await panel.getByLabel('Open calibration').setInputFiles(scale);
  await expect(panel.getByRole('button', { name: 'Measure length' })).toBeEnabled();
  await page.getByRole('tab', { name: 'Imported geometry' }).click();
  await expect(page.getByTestId('dxf-viewer')).toBeVisible();
  await page.getByRole('tab', { name: 'Source PDF' }).click();
  await expect(panel.getByLabel('PDF page number')).toHaveValue('2');
  await page.locator('.workspace__upload-bar input[type=file]').setInputFiles(path.join(slab, 'slab.pdf'));
  await expect(panel.getByLabel('PDF page number')).toHaveValue('1');
  await panel.getByLabel('Open calibration').setInputFiles(scale);
  await expect(panel.getByRole('alert')).toContainText('different source revision');
  await expect(panel.getByRole('button', { name: 'Measure length' })).toBeDisabled();
  await info.attach('pdf-browser-errors', { body: JSON.stringify(errors), contentType: 'application/json' });
  expect(errors).toEqual([]);
});
