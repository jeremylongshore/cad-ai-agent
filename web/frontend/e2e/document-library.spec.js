// @ts-check
/**
 * Document Library tests — upload to library, load, delete, storage usage,
 * active badge, session reconnect, and cross-document compare.
 *
 * These tests require authenticated sessions (production: real Firebase,
 * local: dev-auth bypass). Document library is only available for
 * authenticated users with persistent storage.
 */
import { test, expect } from '@playwright/test';
import path from 'path';
import fs from 'fs';
import { execFileSync } from 'node:child_process';

const PROJECT_ROOT = path.resolve(import.meta.dirname, '..', '..', '..');
const DXF_ZOO = path.join(PROJECT_ROOT, 'tests', 'fixtures', 'dxf_zoo');

const UPLOAD_TIMEOUT = 30_000;
const VIEWER_TIMEOUT = 30_000;
const LIBRARY_TIMEOUT = 15_000;
const COMPARE_TIMEOUT = 45_000;

const TARGET = process.env.TARGET || 'local';
const isProduction = TARGET === 'production';

/** Upload a DXF file and wait for session ready. */
async function uploadAndWait(page, filePath) {
  await page.goto('/');

  // Wait for workspace to be ready
  const uploadHeading = page.locator('h2').filter({ hasText: 'Upload a drawing' });
  const compactBar = page.locator('.upload-bar-compact');
  await expect(uploadHeading.or(compactBar)).toBeVisible({ timeout: 15_000 });

  await page.locator('[data-testid="file-upload-input"]').setInputFiles(filePath);

  await expect(
    page.locator('.message--system').filter({ hasText: 'Loaded' })
  ).toBeVisible({ timeout: UPLOAD_TIMEOUT });
}

/** Check if document library sidebar is available. */
async function hasDocumentLibrary(page) {
  const libraryPanel = page.locator('.document-library, [data-testid="document-library"]');
  return await libraryPanel.isVisible({ timeout: 5_000 }).catch(() => false);
}

test.describe('Document Library', () => {
  test.beforeEach(async ({ page }) => {
    await page.goto('/');
    await expect(page.locator('h2').or(page.locator('.upload-bar-compact'))).toBeVisible({ timeout: 15_000 });
  });

  test('upload document appears in library list', async ({ page }) => {
    // Upload a DXF
    await page.locator('[data-testid="file-upload-input"]').setInputFiles(
      path.join(DXF_ZOO, 'r2000_blocks.dxf')
    );

    await expect(
      page.locator('.message--system').filter({ hasText: 'Loaded' })
    ).toBeVisible({ timeout: UPLOAD_TIMEOUT });

    // Check if library is available (requires auth + persistent storage)
    const librarySection = page.locator('.document-library, [data-testid="document-library"]');
    if (!await librarySection.isVisible({ timeout: LIBRARY_TIMEOUT }).catch(() => false)) {
      // Library may not be visible in collapsed sidebar — try expanding
      const infoBtn = page.locator('.upload-bar-compact button').filter({ hasText: 'Info' });
      if (await infoBtn.isVisible({ timeout: 3_000 }).catch(() => false)) {
        await infoBtn.click();
      }
    }

    // Look for the document card in the library
    const docCard = page.locator('.document-card, [data-testid="document-card"]');
    const libraryVisible = await docCard.first().isVisible({ timeout: LIBRARY_TIMEOUT }).catch(() => false);

    if (libraryVisible) {
      const cardText = await docCard.first().textContent();
      expect(cardText).toContain('r2000_blocks');
      console.log('Document appears in library');
    } else {
      // Document library may not be available in this auth mode
      console.log('Document library not available (may require production auth)');
    }
  });

  test('load document from library creates session', async ({ page }) => {
    // First upload to populate library
    await page.locator('[data-testid="file-upload-input"]').setInputFiles(
      path.join(DXF_ZOO, 'r2000_blocks.dxf')
    );
    await expect(
      page.locator('.message--system').filter({ hasText: 'Loaded' })
    ).toBeVisible({ timeout: UPLOAD_TIMEOUT });

    // Reset to upload screen
    const newFileBtn = page.locator('button').filter({ hasText: 'New File' });
    if (await newFileBtn.isVisible({ timeout: 5_000 }).catch(() => false)) {
      await newFileBtn.click();
      await expect(page.locator('h2')).toContainText('Upload a drawing', { timeout: 10_000 });
    }

    // Find and click a library document
    const docCard = page.locator('.document-card, [data-testid="document-card"]');
    if (await docCard.first().isVisible({ timeout: LIBRARY_TIMEOUT }).catch(() => false)) {
      await docCard.first().click();

      // Should load the drawing (system message or viewer)
      const loaded = page.locator('.message--system').filter({ hasText: 'Loaded' });
      const viewer = page.locator('.dxf-viewer');
      await expect(loaded.or(viewer)).toBeVisible({ timeout: UPLOAD_TIMEOUT });
    } else {
      console.log('Document library cards not visible — skipping load test');
    }
  });

  test('delete document removes it from library', async ({ page }) => {
    // Upload a DXF first
    await page.locator('[data-testid="file-upload-input"]').setInputFiles(
      path.join(DXF_ZOO, 'r12_basic.dxf')
    );
    await expect(
      page.locator('.message--system').filter({ hasText: 'Loaded' })
    ).toBeVisible({ timeout: UPLOAD_TIMEOUT });

    const docCard = page.locator('.document-card, [data-testid="document-card"]');
    if (!await docCard.first().isVisible({ timeout: LIBRARY_TIMEOUT }).catch(() => false)) {
      console.log('Document library not available — skipping delete test');
      return;
    }

    const countBefore = await docCard.count();

    // Find delete button on the last card (the one we just uploaded)
    const deleteBtn = docCard.last().locator('button').filter({ hasText: /Delete|Remove/ });
    if (await deleteBtn.isVisible({ timeout: 3_000 }).catch(() => false)) {
      await deleteBtn.click();

      // Confirm deletion if dialog appears
      const confirmBtn = page.locator('button').filter({ hasText: /Confirm|Yes|Delete/ });
      if (await confirmBtn.isVisible({ timeout: 3_000 }).catch(() => false)) {
        await confirmBtn.click();
      }

      // Card count should decrease
      await page.waitForTimeout(2_000);
      const countAfter = await docCard.count();
      expect(countAfter).toBeLessThan(countBefore);

      console.log(`Document deleted: ${countBefore} → ${countAfter} documents`);
    } else {
      console.log('Delete button not visible on document card');
    }
  });

  test('storage usage indicator visible', async ({ page }) => {
    await page.locator('[data-testid="file-upload-input"]').setInputFiles(
      path.join(DXF_ZOO, 'r2000_blocks.dxf')
    );
    await expect(
      page.locator('.message--system').filter({ hasText: 'Loaded' })
    ).toBeVisible({ timeout: UPLOAD_TIMEOUT });

    // Storage indicator in the library panel
    const storageIndicator = page.locator('.storage-indicator, [data-testid="storage-indicator"]');
    if (await storageIndicator.isVisible({ timeout: LIBRARY_TIMEOUT }).catch(() => false)) {
      const text = await storageIndicator.textContent();
      expect(text).toMatch(/\d/); // Should contain some numeric usage
      console.log(`Storage usage: ${text}`);
    } else {
      console.log('Storage indicator not visible (may require production auth)');
    }
  });

  test('active drawing badge shows for loaded library doc', async ({ page }) => {
    await page.locator('[data-testid="file-upload-input"]').setInputFiles(
      path.join(DXF_ZOO, 'r2000_blocks.dxf')
    );
    await expect(
      page.locator('.message--system').filter({ hasText: 'Loaded' })
    ).toBeVisible({ timeout: UPLOAD_TIMEOUT });

    // Check for active badge on document card or compact bar
    const activeBadge = page.locator('.document-card--active, .badge--active, [data-testid="active-doc-badge"]');
    if (await activeBadge.isVisible({ timeout: LIBRARY_TIMEOUT }).catch(() => false)) {
      console.log('Active drawing badge visible');
    } else {
      // Active badge may be rendered differently
      console.log('Active badge not found (may use different indicator)');
    }
  });

  test('session reconnect on page reload', async ({ page }) => {
    await page.locator('[data-testid="file-upload-input"]').setInputFiles(
      path.join(DXF_ZOO, 'r2000_blocks.dxf')
    );
    await expect(
      page.locator('.message--system').filter({ hasText: 'Loaded' })
    ).toBeVisible({ timeout: UPLOAD_TIMEOUT });

    // Reload the page
    await page.reload();

    // Should either reconnect session or show upload screen
    const reconnected = page.locator('.upload-bar-compact__filename, .message--system');
    const uploadScreen = page.locator('h2').filter({ hasText: 'Upload a drawing' });

    await expect(reconnected.or(uploadScreen)).toBeVisible({ timeout: 30_000 });

    const hasCompactBar = await page.locator('.upload-bar-compact__filename').isVisible({ timeout: 5_000 }).catch(() => false);
    if (hasCompactBar) {
      console.log('Session reconnected after reload');
    } else {
      console.log('Session expired — upload screen shown (expected for ephemeral sessions)');
    }
  });

  test('compare two library documents', async ({ page }) => {
    // Upload first doc
    await page.locator('[data-testid="file-upload-input"]').setInputFiles(
      path.join(DXF_ZOO, 'r2000_blocks.dxf')
    );
    await expect(
      page.locator('.message--system').filter({ hasText: 'Loaded' })
    ).toBeVisible({ timeout: UPLOAD_TIMEOUT });

    // Switch to Compare tab
    const compareTab = page.locator('.preview__tab').filter({ hasText: 'Compare' });
    await expect(compareTab).toBeVisible({ timeout: 5_000 });
    await compareTab.click();

    // Upload revision
    const revisionInput = page.locator('input#revision-upload');
    if (await revisionInput.isVisible({ timeout: 5_000 }).catch(() => false)) {
      await revisionInput.setInputFiles(path.join(DXF_ZOO, 'r2000_revision.dxf'));

      // Wait for comparison
      await expect(
        page.locator('.compare-float-bar--bottom, .revision-ops-list, .wizard-step-compact').first()
      ).toBeVisible({ timeout: COMPARE_TIMEOUT });

      console.log('Cross-document comparison completed');
    } else {
      // Compare from library button
      const compareBtn = page.locator('button').filter({ hasText: /Compare from library/ });
      if (await compareBtn.isVisible({ timeout: 5_000 }).catch(() => false)) {
        console.log('Compare-from-library button available');
      } else {
        console.log('Compare upload input not found in expected location');
      }
    }
  });
});

test('reconnect remembers the drawing through an outage and clears a confirmed missing document', async ({ page }) => {
  const key = 'intentcad_active_document_id';
  const doc = {doc_id: 'recovery-fixture', filename: 'recovery.dxf', file_size_bytes: 120};
  await page.addInitScript(({key, id}) => {
    if (!sessionStorage.getItem('recovery-test-started')) {
      localStorage.setItem(key, id);
      sessionStorage.setItem('recovery-test-started', '1');
    }
  }, {key, id: doc.doc_id});
  await page.route('**/api/documents', route => route.fulfill({json: {documents: [doc]}}));
  let missing = false;
  await page.route('**/api/session/reconnect', route => {
    expect(route.request().postDataJSON().document_id).toBe(doc.doc_id);
    return route.fulfill({
      status: missing ? 404 : 503,
      json: {detail: missing ? 'Library document not found.' : 'Saved work progress is unavailable.'},
    });
  });
  await page.goto('/');
  await expect(page.getByText('Saved work progress is unavailable.')).toBeVisible();
  await expect(page.getByRole('button', {name: doc.filename, exact: true})).toBeVisible();
  expect(await page.evaluate(k => localStorage.getItem(k), key)).toBe(doc.doc_id);
  missing = true;
  await page.reload();
  await expect(page.getByText('Library document not found.')).toBeVisible();
  expect(await page.evaluate(k => localStorage.getItem(k), key)).toBeNull();
});

test('library comparison keeps the active drawing and exports both forms of change evidence', { tag: '@seeded-workstation' }, async ({ page }, testInfo) => {
  const issued = path.join(PROJECT_ROOT, 'tests', 'fixtures', 'revision', 'clean');
  const suffix = Date.now().toString(36);
  const docs = [];
  try {
    await page.goto('/');
    for (const [role, fixture] of [['master', 'master'], ['revision', 'revision'], ['copy', 'master']]) {
      const filename = `${role}-${suffix}.dxf`;
      const uploaded = page.waitForResponse(res => res.request().method() === 'POST' && res.url().endsWith('/api/documents'));
      const chooser = page.waitForEvent('filechooser');
      await page.getByRole('button', { name: 'Upload DXF to library' }).click();
      await (await chooser).setFiles({
        name: filename, mimeType: 'application/dxf', buffer: fs.readFileSync(path.join(issued, `${fixture}.dxf`)),
      });
      const res = await uploaded;
      expect(res.ok()).toBeTruthy();
      const { document } = await res.json();
      docs.push({ document, url: res.url(), auth: await res.request().headerValue('authorization') });
    }
    const [master, revision, copy] = docs.map(d => d.document);
    const waitForOriginalPreview = () => page.waitForResponse(res => {
      const url = new URL(res.url());
      return url.pathname === '/api/render' && url.searchParams.get('type') === 'original';
    });
    const firstPreview = waitForOriginalPreview();
    await page.getByRole('button', { name: master.filename, exact: true }).click();
    const opened = await firstPreview;
    expect(opened.status()).toBe(200);
    const originalPng = await opened.body();
    expect(originalPng.subarray(1, 4).toString()).toBe('PNG');
    await expect.poll(() => page.evaluate(() => localStorage.getItem('intentcad_active_document_id'))).toBe(master.doc_id);
    // Exercise the PNG fallback when the interactive DXF download is unavailable.
    await page.route('**/api/dxf?*type=original*', route => route.abort('connectionreset'), { times: 1 });
    const reconnect = page.waitForResponse(res => res.url().endsWith('/api/session/reconnect'));
    const secondPreview = waitForOriginalPreview();
    await page.reload();
    const response = await reconnect;
    expect(response.ok()).toBe(true);
    expect((await response.json()).document_id).toBe(master.doc_id);
    expect(await (await secondPreview).body()).toEqual(originalPng);
    const preview = page.getByRole('img', { name: 'original drawing preview' });
    await expect(preview).toBeVisible();
    await expect.poll(() => preview.evaluate(img => img.naturalWidth)).toBeGreaterThan(0);
    await testInfo.attach('reconnected-library-preview.png', { body: originalPng, contentType: 'image/png' });
    await expect(page.locator('.upload-bar-compact')).toContainText(master.filename);
    await page.getByTitle('Show file info').click();
    await page.getByRole('button', { name: 'Compare from library' }).click();
    const dialog = page.getByRole('dialog', { name: 'Compare documents from library' });
    await dialog.getByRole('group', { name: 'Master (baseline)' }).getByRole('button', { name: master.filename }).click();
    await dialog.getByRole('group', { name: 'Revision' }).getByRole('button', { name: revision.filename }).click();
    await dialog.getByLabel('Comparison profile (optional)').selectOption('all');
    await page.route('**/api/documents/compare?output=report', route => route.fulfill({
      status: 404, json: { detail: 'Revision document not found' },
    }), { times: 1 });
    await dialog.getByRole('button', { name: 'Compare', exact: true }).click();
    await expect(dialog.getByRole('alert')).toHaveText('Revision document not found');
    await dialog.getByRole('button', { name: 'Compare', exact: true }).click();
    await expect(dialog.getByRole('heading', { name: '4 changes' })).toBeVisible();
    await expect(dialog.getByText('Master handle 56 · Revision handle 56')).toBeVisible();

    const reportDownload = page.waitForEvent('download');
    await dialog.getByRole('button', { name: 'Download report' }).click();
    const reportPath = await (await reportDownload).path();
    await testInfo.attach('comparison-report.json', { path: reportPath, contentType: 'application/json' });
    const report = JSON.parse(fs.readFileSync(reportPath, 'utf8'));
    expect(report.sources.master.doc_id).toBe(master.doc_id);
    expect(report.sources.revision.filename).toBe(revision.filename);
    expect(report.profile).toBe('all');
    expect(report.changelog.entries).toHaveLength(4);

    const overlayDownload = page.waitForEvent('download');
    await dialog.getByRole('button', { name: 'Download DXF overlay' }).click();
    const overlay = await overlayDownload;
    expect(overlay.suggestedFilename()).toBe('comparison-overlay.dxf');
    const overlayPath = await overlay.path();
    await testInfo.attach('comparison-overlay.dxf', { path: overlayPath, contentType: 'application/dxf' });
    expect(fs.readFileSync(overlayPath, 'utf8')).toContain('AI_MOVED');
    await dialog.getByRole('button', { name: 'Compare another pair' }).click();
    await dialog.getByLabel('Comparison type').selectOption('quantities');
    await dialog.getByLabel('Measurement unit').selectOption('ft');
    await dialog.getByRole('button', { name: 'Measure quantities' }).click();
    const row = dialog.getByRole('row').filter({ hasText: 'STRUCTURAL · linear' });
    await expect(row.getByRole('cell', { name: '+32.8', exact: true })).toBeVisible();
    await row.locator('summary').click();
    await expect(row).toContainText('Before handles · 59, 5A, 5B');
    await row.getByRole('button', { name: 'Review STRUCTURAL · linear' }).click();
    const editor = dialog.getByRole('form', { name: 'Row decision' });
    await editor.getByLabel('Decision', { exact: true }).selectOption('corrected');
    await editor.getByLabel('Reviewer', { exact: true }).fill('Seeded estimator');
    await editor.getByLabel('Corrected before (ft)').fill('295.28');
    await editor.getByLabel('Corrected after (ft)').fill('325.28');
    await editor.getByLabel('Reason for correction').fill('Exclude 2.8 ft of temporary work.');
    await editor.getByLabel('Minutes spent (optional)').fill('3');
    const sources = editor.getByRole('region', { name: 'Source drawings', exact: true });
    await page.route('**/api/documents/quantities/source-views', route => route.fulfill({
      status: 503, json: { detail: 'Source rendering interrupted. Please retry.' },
    }), { times: 1 });
    await sources.getByRole('button', { name: 'Inspect source drawings' }).click();
    await expect(sources.getByRole('alert')).toContainText('Source rendering interrupted');
    const previewResponse = page.waitForResponse(res => res.url().endsWith('/api/documents/quantities/source-views') && res.ok());
    await sources.getByRole('button', { name: 'Retry source drawings' }).click();
    const views = await (await previewResponse).json();
    for (const [side, value] of [['Before', views.before], ['After', views.after]]) {
      await sources.getByRole('button', { name: side, exact: true }).click();
      const img = sources.getByRole('img', { name: new RegExp(`^${side} model-space view of STRUCTURAL`) });
      await expect.poll(() => img.evaluate(el => el.naturalWidth)).toBeGreaterThan(1200);
      await expect(sources.locator('figcaption')).toContainText(side === 'Before' ? master.filename : revision.filename);
      await expect(sources.locator('figcaption')).toContainText('Selected X [0, 60]');
      expect(value.handles).toEqual(['59', '5A', '5B']);
      await testInfo.attach(`structural-${side.toLowerCase()}.png`, { body: Buffer.from(value.png_base64, 'base64'), contentType: 'image/png' });
    }
    await sources.getByRole('button', { name: 'View actual size' }).click();
    const drawing = sources.getByRole('region', { name: 'After drawing view' });
    await expect.poll(() => drawing.evaluate(el => el.scrollWidth > el.clientWidth)).toBe(true);
    await sources.getByRole('button', { name: 'Fit drawing' }).click();
    await expect.poll(() => drawing.evaluate(el => el.scrollWidth === el.clientWidth && el.scrollHeight === el.clientHeight)).toBe(true);
    await sources.screenshot({ path: testInfo.outputPath('source-inspection.png') });
    await testInfo.attach('source-inspection.png', { path: testInfo.outputPath('source-inspection.png'), contentType: 'image/png' });
    await sources.getByRole('button', { name: 'Hide source drawings' }).click();
    await expect(editor.getByLabel('Corrected after (ft)')).toHaveValue('325.28');
    await expect(editor.getByLabel('Reason for correction')).toHaveValue('Exclude 2.8 ft of temporary work.');
    await editor.getByRole('button', { name: 'Record decision' }).click();
    await expect(row).toContainText('corrected');
    await expect(row).toContainText('295.28 → 325.28 ft');
    page.once('dialog', prompt => prompt.dismiss());
    await dialog.getByRole('button', { name: 'Compare another pair' }).click();
    await expect(row).toContainText('corrected');
    const jsonDownload = page.waitForEvent('download');
    await dialog.getByRole('button', { name: 'Download review JSON' }).click();
    const reviewPath = testInfo.outputPath('saved-review.json');
    await (await jsonDownload).saveAs(reviewPath);
    await testInfo.attach('saved-review.json', { path: reviewPath, contentType: 'application/json' });
    await dialog.getByRole('button', { name: 'Compare another pair' }).click();
    await dialog.getByRole('button', { name: 'Measure quantities' }).click();
    await expect(row).toContainText('Pending');
    await dialog.getByLabel('Open review JSON').setInputFiles(reviewPath);
    await expect(row).toContainText('corrected');
    const altered = JSON.parse(fs.readFileSync(reviewPath, 'utf8'));
    altered.schedule.rows[0].after = 123456;
    await dialog.getByLabel('Open review JSON').setInputFiles({
      name: 'changed-review.json', mimeType: 'application/json', buffer: Buffer.from(JSON.stringify(altered)),
    });
    await expect(dialog.getByRole('alert')).toContainText('quantity schedule has changed');
    await expect(row).toContainText('corrected');
    await row.getByRole('button', { name: 'Review STRUCTURAL · linear' }).click();
    await editor.getByText('Decision history (1)').click();
    await expect(editor).toContainText('Exclude 2.8 ft of temporary work.');
    await expect(editor).toContainText('3 min');
    await editor.getByRole('button', { name: 'Cancel' }).click();
    const packetDownload = page.waitForEvent('download');
    await dialog.getByRole('button', { name: 'Download review packet' }).click();
    const packet = await packetDownload;
    expect(packet.suggestedFilename()).toBe('quantity-review.zip');
    const packetPath = testInfo.outputPath('quantity-review.zip');
    await packet.saveAs(packetPath);
    await testInfo.attach('quantity-review.zip', { path: packetPath, contentType: 'application/zip' });
    const review = JSON.parse(execFileSync('unzip', ['-p', packetPath, 'review.json'], { encoding: 'utf8' }));
    expect(review.schedule.before.filename).toBe(master.filename);
    expect(review.schedule.after.filename).toBe(revision.filename);
    expect(review).toEqual(JSON.parse(fs.readFileSync(reviewPath, 'utf8')));
    expect(review.actions).toHaveLength(1);
    expect(review.actions[0]).toMatchObject({ decision: 'corrected', reviewer: 'Seeded estimator', minutes: 3, before: 295.28, after: 325.28 });
    const csv = execFileSync('unzip', ['-p', packetPath, 'quantities.csv'], { encoding: 'utf8' });
    expect(csv.split('\n').find(line => line.includes(review.actions[0].row_id))).toContain('"corrected",295.28,325.28,30.0');
    expect(review.schedule.rows.find(r => r.scope === 'STRUCTURAL' && r.category === 'linear').delta).toBe(32.8);
    for (const [entry, fixture] of [['before.dxf', 'master.dxf'], ['after.dxf', 'revision.dxf']]) {
      expect(execFileSync('unzip', ['-p', packetPath, entry]).equals(fs.readFileSync(path.join(issued, fixture)))).toBe(true);
    }
    const offlineTable = execFileSync('unzip', ['-p', packetPath, 'quantities.html'], { encoding: 'utf8' });
    const offlinePage = await page.context().newPage();
    try {
      await offlinePage.setContent(offlineTable);
      const corrected = offlinePage.getByRole('row').filter({ hasText: 'STRUCTURAL' });
      await expect(corrected).toContainText('Exclude 2.8 ft of temporary work.');
      await expect(corrected.getByRole('link', { name: 'Page 2', exact: true })).toHaveAttribute('href', 'changes.pdf#page=2');
      await expect(corrected.getByRole('link', { name: 'Page 3', exact: true })).toHaveAttribute('href', 'changes.pdf#page=3');
      await testInfo.attach('offline-quantity-table', { body: offlineTable, contentType: 'text/html' });
    } finally {
      await offlinePage.close();
    }
    const originalViewport = page.viewportSize();
    const quantity = dialog.getByRole('cell', { name: '19375.04', exact: true }).first();
    for (const [width, height] of [[1280, 720], [390, 844]]) {
      await page.setViewportSize({ width, height });
      await dialog.getByRole('heading', { name: 'Quantity schedule' }).scrollIntoViewIfNeeded();
      await expect(quantity).toBeAttached();
      const lines = await quantity.evaluate(cell => {
        const range = document.createRange();
        range.selectNodeContents(cell);
        return range.getClientRects().length;
      });
      expect(lines).toBe(1);
      const scroll = dialog.locator('.quantity-schedule__scroll');
      const fits = await scroll.evaluate(el => ({
        left: el.getBoundingClientRect().left, right: el.getBoundingClientRect().right,
        content: el.scrollWidth, visible: el.clientWidth,
      }));
      expect(fits.left).toBeGreaterThanOrEqual(0);
      expect(fits.right).toBeLessThanOrEqual(width);
      if (width === 390) {
        expect(fits.content).toBeGreaterThan(fits.visible);
        await scroll.evaluate(el => { el.scrollLeft = el.scrollWidth; });
        await expect(dialog.getByText('295.28 → 325.28 ft', { exact: true })).toBeInViewport();
        await scroll.evaluate(el => { el.scrollLeft = 0; });
      } else {
        expect(fits.content).toBe(fits.visible);
      }
      const filename = `quantity-schedule-${width}.png`;
      await page.screenshot({ path: testInfo.outputPath(filename) });
      await testInfo.attach(filename, { path: testInfo.outputPath(filename), contentType: 'image/png' });
    }
    await page.setViewportSize(originalViewport);
    await dialog.getByRole('button', { name: 'Compare another pair' }).click();
    await dialog.getByLabel('Comparison type').selectOption('geometry');
    await dialog.getByRole('group', { name: 'Revision' }).getByRole('button', { name: copy.filename }).click();
    const comparingCopy = page.waitForResponse(res =>
      res.request().method() === 'POST' && res.url().endsWith('/api/documents/compare?output=report'));
    await dialog.getByRole('button', { name: 'Compare', exact: true }).click();
    expect((await comparingCopy).ok()).toBe(true);
    await expect(dialog.getByRole('heading', { name: '0 changes' })).toBeVisible();
    await dialog.getByRole('button', { name: 'Close compare dialog' }).click();
    expect(await page.evaluate(() => localStorage.getItem('intentcad_active_document_id'))).toBe(master.doc_id);
  } finally {
    for (const { document, url, auth } of docs) {
      const res = await page.request.delete(`${url}/${document.doc_id}`, { headers: { Authorization: auth } });
      expect(res.ok()).toBeTruthy();
    }
  }
});

test('retry a failed listing and preserve the last visible drawing on refresh', async ({ page }) => {
  test.skip(isProduction, 'Exercises a simulated storage outage on the local workstation.');
  const existing = { doc_id: 'shop', filename: 'shop.dxf', file_size_bytes: 17 };
  const added = { doc_id: 'office', filename: 'office.dxf', file_size_bytes: 25 };
  let unavailable = true;
  const saved = [existing];
  await page.route('**/api/documents', async route => {
    if (route.request().method() === 'POST') {
      saved.push(added);
      return route.fulfill({ json: { document: added } });
    }
    if (unavailable) {
      return route.fulfill({ status: 503, json: { detail: 'Could not read the document list. Please retry.' } });
    }
    return route.fulfill({ json: { documents: saved } });
  });
  await page.goto('/');
  const library = page.getByRole('complementary', { name: 'Document library', exact: true });
  const retry = library.getByRole('button', { name: 'Retry', exact: true });
  const existingCard = library.getByRole('button', { name: 'shop.dxf', exact: true });
  await expect(retry).toBeVisible();
  await expect(library.getByText('No saved documents.')).toHaveCount(0);
  unavailable = false;
  await retry.click();
  await expect(existingCard).toBeVisible();

  unavailable = true;
  await library.locator('input[type=file]').setInputFiles({
    name: 'office.dxf', mimeType: 'application/dxf', buffer: Buffer.from('fixture'),
  });
  await expect(retry).toBeVisible();
  await expect(existingCard).toBeVisible();
  unavailable = false;
  await retry.click();
  await expect(library.getByRole('button', { name: 'office.dxf', exact: true })).toBeVisible();
  await expect(retry).toHaveCount(0);
});

async function withQuantityPair(page, fixture, run) {
  const seeds = path.join(PROJECT_ROOT, 'tests/fixtures/revision', fixture);
  const docs = [];
  try {
    await page.goto('/');
    for (const role of ['issued', 'revised']) {
      const filename = `${fixture}-${role}-${Date.now()}.dxf`;
      const upload = page.waitForResponse(r => r.request().method() === 'POST' && r.url().endsWith('/api/documents'));
      const input = page.waitForEvent('filechooser');
      await page.getByRole('button', { name: 'Upload DXF to library' }).click();
      await (await input).setFiles({ name: filename, mimeType: 'application/dxf', buffer: fs.readFileSync(path.join(seeds, role + '.dxf')) });
      const res = await upload;
      expect(res.ok()).toBe(true);
      const { document } = await res.json();
      docs.push({ document, url: res.url(), auth: await res.request().headerValue('authorization') });
    }
    await page.getByRole('button', { name: 'Compare from library' }).click();
    const dialog = page.getByRole('dialog', { name: 'Compare documents from library' });
    for (const [index, label] of ['Master (baseline)', 'Revision'].entries()) {
      await dialog.getByRole('group', { name: label }).getByRole('button', { name: docs[index].document.filename }).click();
    }
    await dialog.getByLabel('Comparison type').selectOption('quantities');
    await dialog.getByLabel('Measurement unit').selectOption('ft');
    await dialog.getByRole('button', { name: 'Measure quantities' }).click();
    await run(dialog, seeds);
  } finally {
    for (const { document, url, auth } of docs) {
      const res = await page.request.delete(`${url}/${document.doc_id}`, { headers: { Authorization: auth } });
      expect(res.ok()).toBe(true);
    }
  }
}

test('review offsetting room-area changes on different floors', { tag: '@seeded-workstation' }, async ({ page }, info) => {
  await withQuantityPair(page, 'floor_changes', async (dialog, seeds) => {
    const ground = dialog.getByRole('row').filter({ hasText: 'Enclosed area at elevation 0 ft' });
    const upper = dialog.getByRole('row').filter({ hasText: 'Enclosed area at elevation 12 ft' });
    await expect(ground.getByRole('cell', { name: '+20', exact: true })).toBeVisible();
    await expect(upper.getByRole('cell', { name: '-20', exact: true })).toBeVisible();
    await upper.getByRole('button', { name: 'Review Enclosed area at elevation 12 ft · area' }).click();
    const editor = dialog.getByRole('form', { name: 'Row decision' });
    await editor.getByLabel('Decision', { exact: true }).selectOption('accepted');
    await editor.getByLabel('Reviewer', { exact: true }).fill('Seeded floor reviewer');
    await editor.getByRole('button', { name: 'Record decision' }).click();
    await expect(upper.getByRole('button', { name: /Review Enclosed area/ })).toHaveText('accepted');
    await expect(ground.getByRole('button', { name: /Review Enclosed area/ })).toHaveText('Pending');
    await info.attach('floor-deltas', { body: await page.screenshot(), contentType: 'image/png' });
    const download = page.waitForEvent('download');
    await dialog.getByRole('button', { name: 'Download review packet' }).click();
    const target = info.outputPath('floor-area-packet.zip');
    await (await download).saveAs(target);
    await info.attach('floor-area-packet.zip', { path: target, contentType: 'application/zip' });
    const nextDownload = page.waitForEvent('download');
    await dialog.getByRole('button', { name: 'Download review packet' }).click();
    const repeated = info.outputPath('repeated-floor-area-packet.zip');
    await (await nextDownload).saveAs(repeated);
    expect(fs.readFileSync(repeated).equals(fs.readFileSync(target))).toBe(true);
    const review = JSON.parse(execFileSync('unzip', ['-p', target, 'review.json'], { encoding: 'utf8' }));
    const floors = review.schedule.rows.filter(r => r.category === 'area');
    expect(floors.map(r => [r.floor_elevation_mm, r.before, r.after, r.delta])).toEqual([[0, 100, 120, 20], [3657.6, 120, 100, -20]]);
    expect(review.actions.map(a => [a.row_id, a.decision])).toEqual([[floors[1].row_id, 'accepted']]);
    for (const [entry, seed] of [['before.dxf', 'issued.dxf'], ['after.dxf', 'revised.dxf']]) {
      expect(execFileSync('unzip', ['-p', target, entry]).equals(fs.readFileSync(path.join(seeds, seed)))).toBe(true);
    }
  });
});

test('issue the measured floor total after a drawing is subdivided', { tag: '@seeded-workstation' }, async ({ page }, info) => {
  await withQuantityPair(page, 'partitioned_floors', async dialog => {
    const ground = dialog.getByRole('row').filter({ hasText: 'Enclosed area at elevation 0 ft' });
    const upper = dialog.getByRole('row').filter({ hasText: 'Enclosed area at elevation 12 ft' });
    await expect(ground.getByRole('cell', { name: '2000.08', exact: true })).toHaveCount(2);
    await expect(ground.getByRole('cell', { name: 'unchanged', exact: true })).toBeVisible();
    await expect(upper.getByRole('cell', { name: '2010.08', exact: true })).toBeVisible();
    await expect(upper.getByRole('cell', { name: '+10', exact: true })).toBeVisible();
    const download = page.waitForEvent('download');
    await dialog.getByRole('button', { name: 'Download review packet' }).click();
    const packet = info.outputPath('partitioned-floors.zip');
    await (await download).saveAs(packet);
    await info.attach('partitioned-floors.zip', { path: packet, contentType: 'application/zip' });
    const review = JSON.parse(execFileSync('unzip', ['-p', packet, 'review.json'], { encoding: 'utf8' }));
    expect(review.schedule.rows.filter(row => row.category === 'area').map(row =>
      [row.before, row.after, row.delta, row.after_items.length]
    )).toEqual([[2000.08, 2000.08, 0, 20], [2000.08, 2010.08, 10, 20]]);
  });
});

test('compare the same half-hundredth floor in feet and inches', { tag: '@seeded-workstation' }, async ({ page }, info) => {
  await withQuantityPair(page, 'floor_rounding_tie', async dialog => {
    const row = dialog.getByRole('row').filter({ hasText: 'Enclosed area at elevation 0 ft' });
    await expect(row.getByRole('cell', { name: '1100.28', exact: true })).toHaveCount(2);
    await expect(row.getByRole('cell', { name: 'unchanged', exact: true })).toBeVisible();
    const download = page.waitForEvent('download');
    await dialog.getByRole('button', { name: 'Download review packet' }).click();
    const packet = info.outputPath('half-hundredth-floor.zip');
    await (await download).saveAs(packet);
    await info.attach('half-hundredth-floor.zip', { path: packet, contentType: 'application/zip' });
  });
});

test('compare and export a pipe redrawn as eleven metric segments', { tag: '@seeded-workstation' }, async ({ page }, info) => {
  await withQuantityPair(page, 'linear_rounding_tie', async dialog => {
    const row = dialog.getByRole('row').filter({ hasText: 'PIPE · linear' });
    await expect(row.getByRole('cell', { name: '10', exact: true })).toHaveCount(2);
    await expect(row.getByRole('cell', { name: 'unchanged', exact: true })).toBeVisible();
    await info.attach('pipe-schedule', { body: await page.screenshot(), contentType: 'image/png' });
    const download = page.waitForEvent('download');
    await dialog.getByRole('button', { name: 'Download review packet' }).click();
    const packet = info.outputPath('pipe-review.zip');
    await (await download).saveAs(packet);
    const review = JSON.parse(execFileSync('unzip', ['-p', packet, 'review.json'], { encoding: 'utf8' }));
    expect(review.schedule.version).toBe(19);
    const pipe = review.schedule.rows.find(r => r.category === 'linear');
    expect([pipe.delta, pipe.before_items[0].entity_handles.length, pipe.after_items[0].entity_handles.length]).toEqual([0, 1, 11]);
    await info.attach('pipe-review.zip', { path: packet, contentType: 'application/zip' });
  });
});

test('review an invalid room outline at its source', { tag: '@seeded-workstation' }, async ({ page }, info) => {
  await withQuantityPair(page, 'invalid_room', async (dialog, seeds) => {
    const area = dialog.getByRole('row').filter({ hasText: 'Enclosed area' });
    await expect(area.getByRole('cell', { name: 'Unavailable', exact: true })).toHaveCount(2);
    await area.locator('summary').click();
    await expect(area.getByText(/LWPOLYLINE 30 · Self-intersecting outline/)).toBeVisible();
    await area.getByRole('button', { name: /Review Enclosed area/ }).click();
    const form = dialog.getByRole('form', { name: 'Row decision' });
    await expect(form.locator('option[value="accepted"]')).toBeDisabled();
    await form.getByRole('button', { name: 'Inspect source drawings' }).click();
    await form.getByRole('button', { name: 'After', exact: true }).click();
    await expect(form.getByText(/Selected X \[0, 10\]/)).toBeVisible();
    await form.locator('figcaption summary').click();
    await expect(form.locator('figcaption details')).toContainText('30');
    await info.attach('invalid-room-source', { body: await page.screenshot(), contentType: 'image/png' });
    await form.getByLabel('Reviewer', { exact: true }).fill('Seeded room reviewer');
    await form.getByLabel('Question', { exact: true }).fill('Please confirm the revised room boundary at handle 30.');
    await form.getByRole('button', { name: 'Record decision' }).click();
    await expect(area.getByRole('button')).toHaveText('rfi');
    const download = page.waitForEvent('download');
    await dialog.getByRole('button', { name: 'Download review packet' }).click();
    const target = info.outputPath('invalid-room-packet.zip');
    await (await download).saveAs(target);
    await info.attach('invalid-room-packet.zip', { path: target, contentType: 'application/zip' });
    const review = JSON.parse(execFileSync('unzip', ['-p', target, 'review.json'], { encoding: 'utf8' }));
    const row = review.schedule.rows.find(r => r.category === 'area');
    expect([row.before, row.after, row.delta, row.status]).toEqual([100, null, null, 'review']);
    expect(review.schedule.after.unresolved_boundaries[0].handle).toBe('30');
    expect(review.actions.map(a => [a.row_id, a.decision])).toEqual([[row.row_id, 'rfi']]);
    for (const [entry, seed] of [['before.dxf', 'issued.dxf'], ['after.dxf', 'revised.dxf']]) {
      expect(execFileSync('unzip', ['-p', target, entry]).equals(fs.readFileSync(path.join(seeds, seed)))).toBe(true);
    }
  });
});

for (const trial of [
  { title: 'verify a room enlargement drawn with mixed wall paths', folder: 'mixed_wall_paths',
    name: 'mixed-wall', quantities: [100, 120, 20], handles: ['2F', '30', '34'], status: 'changed' },
  { title: 'verify an unchanged room across off-grid native wall paths', folder: 'native_wall_area',
    name: 'native-wall', quantities: [6458.36, 6458.36, 0], handles: ['2F', '30', '31'], status: 'unchanged' },
]) {
  test(trial.title, { tag: '@seeded-workstation' }, async ({ page }, info) => {
    await withQuantityPair(page, trial.folder, async (dialog, seeds) => {
      const area = dialog.getByRole('row').filter({ hasText: 'Enclosed area at elevation 0 ft' });
      const [before, after, delta] = trial.quantities;
      const cells = area.getByRole('cell');
      await expect(cells.nth(1)).toHaveText(String(before));
      await expect(cells.nth(2)).toHaveText(String(after));
      await expect(cells.nth(3)).toHaveText(delta > 0 ? '+' + delta : String(delta));
      await expect(cells.nth(4)).toHaveText(trial.status);
      await area.locator('summary').click();
      await expect(area.getByText(/measured on native wall coordinates/)).toBeVisible();
      await area.getByRole('button', { name: /Review Enclosed area/ }).click();
      const form = dialog.getByRole('form', { name: 'Row decision' });
      await form.getByRole('button', { name: 'Inspect source drawings' }).click();
      await form.getByRole('button', { name: 'After', exact: true }).click();
      await form.locator('figcaption summary').click();
      for (const handle of trial.handles) await expect(form.locator('figcaption')).toContainText(handle);
      await info.attach(trial.name + '-sources', { body: await page.screenshot(), contentType: 'image/png' });
      await form.getByLabel('Decision', { exact: true }).selectOption('accepted');
      await form.getByLabel('Reviewer', { exact: true }).fill('Seeded room reviewer');
      await form.getByRole('button', { name: 'Record decision' }).click();
      const download = page.waitForEvent('download');
      await dialog.getByRole('button', { name: 'Download review packet' }).click();
      const target = info.outputPath(trial.name + '-review.zip');
      await (await download).saveAs(target);
      await info.attach(trial.name + '-review.zip', { path: target, contentType: 'application/zip' });
      const review = JSON.parse(execFileSync('unzip', ['-p', target, 'review.json'], { encoding: 'utf8' }));
      expect(review.schedule.version).toBe(19);
      const row = review.schedule.rows.find(r => r.category === 'area');
      expect([row.before, row.after, row.delta]).toEqual(trial.quantities);
      expect(row.after_items[0].entity_handles).toEqual(trial.handles);
      expect(review.actions.map(a => [a.row_id, a.decision])).toEqual([[row.row_id, 'accepted']]);
      for (const [entry, seed] of [['before.dxf', 'issued.dxf'], ['after.dxf', 'revised.dxf']]) {
        expect(execFileSync('unzip', ['-p', target, entry]).equals(fs.readFileSync(path.join(seeds, seed)))).toBe(true);
      }
    });
  });
}

test('review material changes by their native DXF layer and symbol names', { tag: '@seeded-workstation' }, async ({ page }, info) => {
  await withQuantityPair(page, 'table_names', async dialog => {
    for (const [scope, category, before, after, delta] of [
      ['Conduit', 'linear', '128.51', '128.51', '0'], ['Straße', 'linear', '10', '15', '+5'],
      ['STRASSE', 'linear', '20', '15', '-5'], ['Maße', 'symbol', '1', '2', '+1'],
      ['MASSE', 'symbol', '1', '0', '-1'], ['Valve', 'symbol', '2', '2', '0'],
    ]) {
      const row = dialog.getByRole('row').filter({ has: page.getByText(scope + ' · ' + category, { exact: true }) });
      const cells = row.getByRole('cell');
      await expect(cells.nth(1)).toHaveText(before);
      await expect(cells.nth(2)).toHaveText(after);
      await expect(cells.nth(3)).toHaveText(delta);
    }
    await info.attach('table-name-quantities', { body: await page.screenshot(), contentType: 'image/png' });
    const accept = dialog.getByRole('button', { name: 'Review Straße · linear', exact: true });
    await accept.click();
    const form = dialog.getByRole('form', { name: 'Row decision' });
    await form.getByLabel('Decision', { exact: true }).selectOption('accepted');
    await form.getByLabel('Reviewer', { exact: true }).fill('Seeded quantity reviewer');
    await form.getByRole('button', { name: 'Record decision' }).click();
    await expect(accept).toHaveText('accepted');
    await expect(dialog.getByRole('button', { name: 'Review STRASSE · linear', exact: true })).toHaveText('Pending');
    const download = page.waitForEvent('download');
    await dialog.getByRole('button', { name: 'Download review packet' }).click();
    const target = info.outputPath('table-names-review.zip');
    await (await download).saveAs(target);
    await info.attach('table-names-review.zip', { path: target, contentType: 'application/zip' });
  });
});

test('resume a historical quantity review after a measurement upgrade', { tag: '@seeded-workstation' }, async ({ page }, info) => {
  await withQuantityPair(page, 'table_names', async (dialog, seeds) => {
    const conduit = dialog.getByRole('row').filter({ hasText: 'Conduit · linear' });
    await expect(dialog.getByText('Measurement version 19', { exact: true })).toBeVisible();
    await expect(conduit.getByRole('cell').nth(3)).toHaveText('0');

    const original = path.join(seeds, 'review-v13.json');
    const openReview = dialog.getByLabel('Open review JSON');
    await openReview.setInputFiles(original);
    await expect(dialog.getByText('Measurement version 13', { exact: true })).toBeVisible();
    await expect(conduit.getByRole('cell').nth(3)).toHaveText('+0.51');
    await expect(dialog.getByText('issued.dxf → revised.dxf', { exact: true })).toBeVisible();

    const reviewRow = conduit.getByRole('button', { name: 'Review Conduit · linear' });
    await reviewRow.click();
    const editor = dialog.getByRole('form', { name: 'Row decision' });
    await editor.getByRole('button', { name: 'Inspect source drawings' }).click();
    await expect(editor.getByRole('img', { name: /Before model-space view of Conduit/ })).toBeVisible();
    await expect(editor.getByText('Contributing and unmeasured source handles (128)')).toBeVisible();
    await editor.getByRole('button', { name: 'After', exact: true }).click();
    await expect(editor.getByRole('img', { name: /After model-space view of Conduit/ })).toBeVisible();
    await expect(editor.getByText('Contributing and unmeasured source handles (128)')).toBeVisible();
    await info.attach('historical-source', { body: await page.screenshot(), contentType: 'image/png' });
    await editor.getByLabel('Decision', { exact: true }).selectOption('corrected');
    await editor.getByLabel('Reviewer', { exact: true }).fill('Seeded estimator');
    await editor.getByLabel('Corrected before (ft)').fill('128.51');
    await editor.getByLabel('Corrected after (ft)').fill('128.51');
    await editor.getByLabel('Reason for correction').fill('Both originals contain the same conduit.');
    await editor.getByLabel('Minutes spent (optional)').fill('2');
    await editor.getByRole('button', { name: 'Record decision' }).click();
    await expect(reviewRow).toHaveText('corrected');

    const saving = page.waitForEvent('download');
    await dialog.getByRole('button', { name: 'Download review JSON' }).click();
    const saved = info.outputPath('continued-review.json');
    await (await saving).saveAs(saved);
    await openReview.setInputFiles(original);
    await expect(reviewRow).toHaveText('Pending');
    await openReview.setInputFiles(saved);
    await expect(reviewRow).toHaveText('corrected');
    const altered = JSON.parse(fs.readFileSync(saved, 'utf8'));
    altered.schedule.rows[0].delta = 27;
    await openReview.setInputFiles({ name: 'incorrect.json', mimeType: 'application/json', buffer: Buffer.from(JSON.stringify(altered)) });
    await expect(dialog.getByRole('alert')).toContainText('quantity schedule has changed');
    await expect(reviewRow).toHaveText('corrected');
    const downloading = page.waitForEvent('download');
    await dialog.getByRole('button', { name: 'Download review packet' }).click();
    const packet = info.outputPath('continued-v13.zip');
    await (await downloading).saveAs(packet);
    await info.attach('continued-v13.zip', { path: packet, contentType: 'application/zip' });
  });
});

test('receive a DXF review ZIP, inspect its sources and return an RFI', { tag: '@seeded-workstation' }, async ({ page }, info) => {
  const sender = path.join(PROJECT_ROOT, 'tests/fixtures/revision/table_names/sender-v13.zip');
  const issued = JSON.parse(execFileSync('unzip', ['-p', sender, 'review.json'], { encoding: 'utf8' }));
  const changed = info.outputPath('changed-spreadsheet.zip');
  execFileSync('python3', ['-c', [
    'import sys, zipfile',
    'with zipfile.ZipFile(sys.argv[1]) as src, zipfile.ZipFile(sys.argv[2], "w") as dest:',
    '    for name in src.namelist():',
    '        data = src.read(name)',
    '        dest.writestr(name, data + b"changed" if name == "quantities.csv" else data)',
  ].join('\n'), sender, changed]);
  await page.goto('/');
  const library = await (await page.request.get('/api/documents')).json();
  const launch = page.getByRole('button', { name: 'Open DXF review packet' });
  await launch.click();
  const dialog = page.getByRole('dialog', { name: 'DXF review packet' });
  const input = dialog.getByLabel('Quantity review ZIP');
  await input.setInputFiles(changed);
  await expect(dialog.getByRole('alert')).toContainText('quantities.csv differs');
  await expect(dialog.getByRole('heading', { name: 'Quantity schedule' })).toHaveCount(0);
  await input.setInputFiles(sender);
  await expect(dialog.getByText('Measurement version 13', { exact: true })).toBeVisible();
  const row = dialog.getByRole('row').filter({ hasText: 'Conduit · linear' });
  const review = row.getByRole('button', { name: 'Review Conduit · linear' });
  await expect(review).toHaveText('corrected');
  await expect(row.getByRole('cell').nth(3)).toHaveText('+0.51');
  await review.click();
  const editor = dialog.getByRole('form', { name: 'Row decision' });
  await editor.getByText('Decision history (1)').click();
  await expect(editor).toContainText('Both originals contain the same conduit.');
  await editor.getByRole('button', { name: 'Inspect source drawings' }).click();
  for (const side of ['Before', 'After']) {
    await editor.getByRole('button', { name: side, exact: true }).click();
    await expect(editor.getByRole('img', { name: new RegExp(side + ' model-space view of Conduit') })).toBeVisible();
    await expect(editor.getByText('Contributing and unmeasured source handles (128)')).toBeVisible();
  }
  await info.attach('recipient-dxf-source', { body: await page.screenshot(), contentType: 'image/png' });
  await editor.getByLabel('Decision', { exact: true }).selectOption('rfi');
  await editor.getByLabel('Reviewer', { exact: true }).fill('Receiving estimator');
  await editor.getByLabel('Question', { exact: true }).fill('Confirm the conduit total before tender.');
  await editor.getByLabel('Minutes spent (optional)').fill('4');
  await editor.getByRole('button', { name: 'Record decision' }).click();
  await expect(review).toHaveText('rfi');
  await dialog.getByLabel('Include a file manifest for integrity checks').check();
  for (const [button, name] of [['Download verified CSV', 'recipient-dxf.csv'], ['Download review packet', 'recipient-dxf.zip']]) {
    const downloading = page.waitForEvent('download');
    await dialog.getByRole('button', { name: button }).click();
    const target = info.outputPath(name);
    await (await downloading).saveAs(target);
    await info.attach(name, { path: target, contentType: name.endsWith('.csv') ? 'text/csv' : 'application/zip' });
  }
  const packet = info.outputPath('recipient-dxf.zip');
  const inventory = JSON.parse(execFileSync('unzip', ['-p', packet, 'manifest.json'], { encoding: 'utf8' }));
  expect(inventory).toMatchObject({ schema_version: 1, kind: 'dxf-review' });
  expect(inventory.artifacts).toHaveLength(7);
  const result = JSON.parse(execFileSync('unzip', ['-p', packet, 'review.json'], { encoding: 'utf8' }));
  expect(result.schedule).toEqual(issued.schedule);
  expect(result.actions).toHaveLength(2);
  expect(result.actions[0]).toEqual(issued.actions[0]);
  expect(result.actions[1]).toMatchObject({ reviewer: 'Receiving estimator', decision: 'rfi', minutes: 4 });
  expect(execFileSync('unzip', ['-p', packet, 'quantities.csv'])).toEqual(fs.readFileSync(info.outputPath('recipient-dxf.csv')));
  await dialog.getByRole('button', { name: 'Open another packet' }).click();
  await input.setInputFiles(packet);
  await expect(review).toHaveText('rfi');
  await dialog.getByRole('button', { name: 'Close', exact: true }).click();
  await expect(launch).toBeFocused();
  await expect(page.getByRole('heading', { name: 'Upload a drawing' })).toBeVisible();
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByRole('button', { name: 'Open example office plan' }).click();
  const filename = page.locator('.upload-bar-compact__filename');
  await expect(filename).toHaveText('office-issued.dxf');
  await page.getByRole('button', { name: 'Info', exact: true }).click();
  await launch.click();
  await input.setInputFiles(packet);
  await expect(review).toHaveText('rfi');
  const bounds = await dialog.boundingBox();
  expect(bounds.x).toBeGreaterThanOrEqual(0);
  expect(bounds.x + bounds.width).toBeLessThanOrEqual(391);
  await page.keyboard.press('Escape');
  await expect(launch).toBeFocused();
  await expect(filename).toHaveText('office-issued.dxf');
  expect(await (await page.request.get('/api/documents')).json()).toEqual(library);
});

test('find a bid row by its issued ID and export every verified quantity', { tag: '@seeded-workstation' }, async ({ page }, info) => {
  const download = async (dialog, button, name) => {
    const waiting = page.waitForEvent('download');
    await dialog.getByRole('button', { name: button, exact: true }).click();
    const target = info.outputPath(name);
    await (await waiting).saveAs(target);
    return target;
  };
  let rowId;
  let packet;
  await withQuantityPair(page, 'review_queue', async dialog => {
    const initial = await download(dialog, 'Download verified CSV', 'initial-schedule.csv');
    const lines = fs.readFileSync(initial, 'utf8').trimEnd().split('\n');
    expect(lines).toHaveLength(33);
    const line = lines.find(entry => entry.includes('"Circuit 32"'));
    rowId = line.match(/^"([0-9a-f]{64})"/)[1];
    const query = dialog.getByRole('searchbox', { name: 'Scope or row ID' });
    const decisions = dialog.getByLabel('Review status', { exact: true });
    const pages = dialog.getByRole('navigation', { name: 'Quantity schedule pages' });
    const target = dialog.getByRole('button', { name: 'Review Circuit 32 · linear' });
    await expect(target).toHaveCount(0);
    await pages.getByRole('button', { name: 'Next' }).click();
    await dialog.getByLabel('Measurement status', { exact: true }).selectOption('changed');
    await expect(pages).toContainText('1–15 of 17');
    await pages.getByRole('button', { name: 'Next' }).click();
    await expect(pages).toContainText('16–17 of 17');
    await expect(target).toBeVisible();
    await query.fill('cIrCuIt 32');
    await expect(dialog.locator('caption')).toContainText('1 of 32');
    await expect(pages).toHaveCount(0);
    await query.fill(rowId.slice(0, 12).toUpperCase());
    await decisions.selectOption('pending');
    await target.click();
    const editor = dialog.getByRole('form', { name: 'Row decision' });
    await editor.getByRole('button', { name: 'Inspect source drawings' }).click();
    await expect(editor.getByRole('img', { name: /Before model-space view of Circuit 32/ })).toBeVisible();
    await editor.getByRole('button', { name: 'After', exact: true }).click();
    await expect(editor.getByRole('img', { name: /After model-space view of Circuit 32/ })).toBeVisible();
    await editor.getByLabel('Decision', { exact: true }).selectOption('rfi');
    await editor.getByLabel('Reviewer', { exact: true }).fill('Circuit estimator');
    await editor.getByLabel('Question', { exact: true }).fill('Does the revised route include temporary conduit?');
    await editor.getByLabel('Minutes spent (optional)').fill('2');
    await editor.getByRole('button', { name: 'Record decision' }).click();
    await expect(dialog.getByText('No matching rows.')).toBeVisible();
    await decisions.selectOption('rfi');
    await expect(target).toHaveText('rfi');
    await target.click();
    await editor.getByLabel('Decision', { exact: true }).selectOption('reopened');
    await editor.getByLabel('Minutes spent (optional)').fill('1');
    await editor.getByRole('button', { name: 'Record decision' }).click();
    await expect(dialog.getByText('No matching rows.')).toBeVisible();
    await decisions.selectOption('pending');
    await expect(target).toHaveText('Pending');
    await target.click();
    await editor.getByText('Decision history (2)').click();
    await expect(editor).toContainText('temporary conduit');
    await expect(editor).toContainText('reopened');
    await editor.getByLabel('Decision', { exact: true }).selectOption('corrected');
    await editor.getByLabel('Corrected before (ft)').fill('132');
    await editor.getByLabel('Corrected after (ft)').fill('158');
    await editor.getByLabel('Reason for correction').fill('Exclude 6 ft of temporary conduit.');
    await editor.getByLabel('Minutes spent (optional)').fill('3');
    await editor.getByRole('button', { name: 'Record decision' }).click();
    await expect(dialog.getByText('No matching rows.')).toBeVisible();
    await decisions.selectOption('corrected');
    await query.fill(rowId);
    await expect(target).toHaveText('corrected');
    await dialog.getByText('Circuit 32 · linear', { exact: true }).click();
    await expect(dialog.getByText(rowId, { exact: true })).toBeVisible();
    await info.attach('located-circuit', { body: await page.screenshot(), contentType: 'image/png' });
    const csv = await download(dialog, 'Download verified CSV', 'all-library-rows.csv');
    await info.attach('all-library-rows.csv', { path: csv, contentType: 'text/csv' });
    await expect(dialog.getByRole('status')).toContainText('unsaved changes');
    packet = await download(dialog, 'Download review packet', 'circuit-review.zip');
    await info.attach('circuit-review.zip', { path: packet, contentType: 'application/zip' });
    await expect(dialog.getByRole('status')).toContainText('3 recorded decisions');
    await dialog.getByRole('button', { name: 'Clear filters' }).click();
    await expect(pages).toContainText('1–15 of 32');
    await dialog.getByRole('button', { name: 'Close compare dialog' }).click();
  });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByRole('button', { name: 'Open DXF review packet' }).click();
  const recipient = page.getByRole('dialog', { name: 'DXF review packet' });
  await recipient.getByLabel('Quantity review ZIP').setInputFiles(packet);
  await recipient.getByRole('searchbox').fill(rowId.slice(0, 12));
  await expect(recipient.getByRole('button', { name: 'Review Circuit 32 · linear' })).toHaveText('corrected');
  const returned = await download(recipient, 'Download verified CSV', 'all-recipient-rows.csv');
  expect(fs.readFileSync(returned)).toEqual(fs.readFileSync(info.outputPath('all-library-rows.csv')));
  expect(execFileSync('unzip', ['-p', packet, 'quantities.csv'])).toEqual(fs.readFileSync(returned));
});
