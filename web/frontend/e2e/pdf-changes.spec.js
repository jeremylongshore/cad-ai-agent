import { expect, test } from '@playwright/test';
import { createHash } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import path from 'node:path';

const root = path.resolve(import.meta.dirname, '../../..');
const slab = path.join(root, 'src/cad_dxf_agent/examples/slab');
const records = path.join(root, 'tests/fixtures/pdf_review');

test('compare verified slab quantities and reopen the signed difference on both originals', { tag: '@seeded-workstation' }, async ({ page }, info) => {
  // This journey renders both revisions twice and reopens the saved comparison.
  test.slow();
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  const listing = page.waitForResponse(r => r.url().endsWith('/api/documents') && r.request().method() === 'GET');
  await page.goto('/');
  const first = await listing;
  const ids = body => body.documents.map(d => d.doc_id).sort();
  const initialIds = ids(await first.json());
  const auth = await first.request().headerValue('authorization');
  await page.getByRole('button', { name: 'Open example office plan' }).click();
  await page.getByRole('button', { name: 'Info', exact: true }).click();
  const open = page.getByRole('button', { name: 'Compare PDF quantities', exact: true });
  await open.click();
  const dialog = page.getByRole('dialog', { name: 'Compare PDF quantities' });
  const put = (label, file) => dialog.getByLabel(label, { exact: true }).setInputFiles(file);
  const click = name => dialog.getByRole('button', { name, exact: true }).click();
  const submit = async (name, status) => {
    const completed = page.waitForResponse(response =>
      response.url().endsWith('/api/pdf/changes') && response.request().method() === 'POST');
    await click(name);
    expect((await completed).status()).toBe(status);
  };
  const originals = async () => {
    await put('Before PDF', path.join(slab, 'slab.pdf'));
    await put('After PDF', path.join(slab, 'addendum.pdf'));
    await put('Before calibration', path.join(records, 'issued-calibration.json'));
    await put('After calibration', path.join(records, 'calibration.json'));
  };
  await originals();
  await put('Before measurement', path.join(records, 'issued-area.json'));
  await put('After measurement', path.join(records, 'area.json'));
  await dialog.getByLabel('Scope measured on both drawings').fill('Level 01 slab');
  await submit('Calculate change', 200);
  const result = dialog.getByRole('region', { name: 'Verified PDF quantity change' });
  await expect(result.getByLabel('Verified quantity difference')).toHaveText('+60.00 ft²');
  for (const [filename, number, total] of [['slab.pdf', 1, '1120.00 ft²'], ['addendum.pdf', 2, '1180.00 ft²']]) {
    const link = result.getByRole('link', { name: filename + ' · page ' + number });
    const row = result.getByRole('row').filter({ hasText: filename });
    await expect(row).toContainText(total);
    const href = await link.getAttribute('href');
    expect(href.endsWith('#page=' + number)).toBeTruthy();
    const digest = createHash('sha256').update(await readFile(path.join(slab, filename))).digest('hex');
    expect(await link.evaluate(async el => {
      const data = await (await fetch(el.href)).arrayBuffer();
      return Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', data)), b => b.toString(16).padStart(2, '0')).join('');
    })).toBe(digest);
    await row.getByText('Source SHA-256').click();
    await expect(row.getByText(digest)).toBeVisible();
  }
  await result.getByText('Recorded measurement').first().click();
  await expect(result.getByText('Opening 1 · 60 ft²')).toBeVisible();
  for (const label of ['Revision', 'Before', 'After']) {
    const lines = await result.getByText(label, { exact: true }).evaluate(element => {
      const range = document.createRange();
      range.selectNodeContents(element);
      return range.getClientRects().length;
    });
    expect(lines).toBe(1);
  }
  await info.attach('verified-slab-change', { body: await page.screenshot(), contentType: 'image/png' });
  const viewport = page.viewportSize();
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(result.getByLabel('Verified quantity difference')).toBeInViewport();
  expect(await dialog.evaluate(node => node.scrollWidth <= node.clientWidth + 1)).toBe(true);
  await info.attach('verified-slab-change-mobile', { body: await page.screenshot(), contentType: 'image/png' });
  await page.setViewportSize(viewport);
  const download = async (button, name, type) => {
    const event = page.waitForEvent('download');
    await click(button);
    const target = info.outputPath(name);
    await (await event).saveAs(target);
    await info.attach(name, { path: target, contentType: type });
    return target;
  };
  const saved = await download('Save change JSON', 'pdf-change.json', 'application/json');
  await download('Save change CSV', 'pdf-change.csv', 'text/csv');
  await click('Close');
  await open.click();
  await dialog.getByLabel('Comparison mode').selectOption('reopen');
  await originals();
  await put('Saved change JSON', saved);
  await submit('Verify saved change', 200);
  await expect(result.getByLabel('Verified quantity difference')).toHaveText('+60.00 ft²');
  await page.route('**/api/pdf/changes/packet', route => route.fulfill({
    status: 429, contentType: 'application/json', body: JSON.stringify({ detail: 'A comparison is running. Try again.' }),
  }), { times: 1 });
  await click('Download review packet');
  await expect(result.getByRole('alert')).toContainText('Try again');
  await expect(result.getByLabel('Verified quantity difference')).toHaveText('+60.00 ft²');
  const packet = await download('Download review packet', 'pdf-change.zip', 'application/zip');
  const repeated = await download('Download review packet', 'repeated-pdf-change.zip', 'application/zip');
  expect((await readFile(packet)).equals(await readFile(repeated))).toBe(true);
  await expect(result.getByRole('alert')).toHaveCount(0);
  await click('Edit inputs');
  const altered = JSON.parse(await readFile(saved, 'utf8'));
  altered.delta = '600.00';
  await put('Saved change JSON', { name: 'changed.json', mimeType: 'application/json', buffer: Buffer.from(JSON.stringify(altered)) });
  await submit('Verify saved change', 422);
  await expect(dialog.getByRole('alert')).toContainText('differs');
  await expect(dialog.getByRole('button', { name: 'Save change CSV' })).toHaveCount(0);
  await click('Close');
  await expect(page.locator('.workspace__upload-bar')).toContainText('office-issued.dxf');
  const after = await page.request.get(first.url(), { headers: auth ? { Authorization: auth } : {} });
  expect(ids(await after.json())).toEqual(initialIds);
  await info.attach('pdf-change-browser-errors', { body: JSON.stringify(errors), contentType: 'application/json' });
  expect(errors).toEqual([]);
});
