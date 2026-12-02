// @ts-check
import { test, expect } from '@playwright/test';
import path from 'path';
import fs from 'fs';

// Real DXF files from the project's test fixtures
const PROJECT_ROOT = path.resolve(import.meta.dirname, '..', '..', '..');
const DXF_ZOO = path.join(PROJECT_ROOT, 'tests', 'fixtures', 'dxf_zoo');

// Comparison / revision API can be slow (Cloud Run cold start + ezdxf processing)
const COMPARE_TIMEOUT = 45_000;
const APPLY_TIMEOUT = 45_000;

/**
 * Upload a master DXF → navigate to Compare tab → upload a revision DXF.
 * Returns after the comparison result is visible (floating bar, ops list, or compact step).
 */
async function uploadMasterAndRevision(page, masterFile, revisionFile) {
  await page.goto('/');
  await expect(page.getByRole('heading', {name: /Upload a drawing/})).toBeVisible({ timeout: 15_000 });

  // Upload master
  await page.locator('[data-testid="file-upload-input"]').setInputFiles(path.resolve(DXF_ZOO, masterFile));
  await expect(
    page.locator('.message--system').filter({ hasText: 'Loaded' })
  ).toBeVisible({ timeout: 30_000 });

  // Switch to Compare tab
  const compareTab = page.locator('.preview__tab').filter({ hasText: 'Compare' });
  await compareTab.click();
  await expect(compareTab).toHaveClass(/preview__tab--active/);

  // Upload revision
  const revisionInput = page.locator('input#revision-upload');
  await revisionInput.setInputFiles(path.resolve(DXF_ZOO, revisionFile));

  // Wait for any indicator that comparison completed:
  // floating bottom bar, ops list, or compact wizard step
  await expect(
    page.locator('.compare-float-bar--bottom, .revision-ops-list, .wizard-step-compact').first()
  ).toBeVisible({ timeout: COMPARE_TIMEOUT });
}

test.describe('Revision Wizard', () => {
  test('upload revision shows alignment info (method + confidence)', async ({ page }) => {
    await uploadMasterAndRevision(page, 'r2000_blocks.dxf', 'r2000_revision.dxf');

    // Alignment info is now in the floating top bar
    const floatBarTop = page.locator('.compare-float-bar--top');
    await expect(floatBarTop).toBeVisible({ timeout: 5_000 });

    // Method badge inside the top floating bar
    const alignmentBadge = floatBarTop.locator('.badge').filter({
      hasText: /Identity|Translation|Rigid|Anchor|Feature|Manual/,
    });
    await expect(alignmentBadge.first()).toBeVisible({ timeout: 5_000 });

    // Confidence percentage rendered in the floating bar
    const confidenceEl = floatBarTop.locator('.compare-float-bar__confidence');
    const confidenceCount = await confidenceEl.count();
    if (confidenceCount > 0) {
      const confidenceText = await confidenceEl.textContent();
      expect(confidenceText).not.toBeNull();
      console.log(`Alignment confidence: ${confidenceText}`);
    }

    const methodText = await alignmentBadge.first().textContent();
    console.log(`Alignment method: ${methodText}`);
  });

  test('diff summary badges appear (added/removed/modified/moved)', async ({ page }) => {
    await uploadMasterAndRevision(page, 'r2000_blocks.dxf', 'r2000_revision.dxf');

    // Diff summary badges are now floating overlays in the bottom bar
    const floatBarBottom = page.locator('.compare-float-bar--bottom');
    await expect(floatBarBottom).toBeVisible({ timeout: 5_000 });

    const badges = floatBarBottom.locator('.comparison-badge');
    const badgeCount = await badges.count();
    expect(badgeCount).toBeGreaterThanOrEqual(1);

    // At least one category badge should be present
    const addedCount = await floatBarBottom.locator('.comparison-badge--added').count();
    const removedCount = await floatBarBottom.locator('.comparison-badge--removed').count();
    const modifiedCount = await floatBarBottom.locator('.comparison-badge--modified').count();
    const movedCount = await floatBarBottom.locator('.comparison-badge--moved').count();
    const total = addedCount + removedCount + modifiedCount + movedCount;

    expect(total).toBeGreaterThanOrEqual(1);

    console.log(`Diff badges — added: ${addedCount}, removed: ${removedCount}, modified: ${modifiedCount}, moved: ${movedCount}`);
  });

  test('individual ops rendered with approve/reject buttons', async ({ page }) => {
    await uploadMasterAndRevision(page, 'r2000_blocks.dxf', 'r2000_revision.dxf');

    // Revision operation items should appear
    const opItems = page.locator('.revision-op-item');
    await expect(opItems.first()).toBeVisible({ timeout: 5_000 });

    const opCount = await opItems.count();
    expect(opCount).toBeGreaterThanOrEqual(1);

    // Each op item should have approve and reject buttons
    const firstOp = opItems.first();
    const approveBtn = firstOp.locator('button').filter({ hasText: 'Approve' });
    const rejectBtn = firstOp.locator('button').filter({ hasText: 'Reject' });
    await expect(approveBtn).toBeVisible();
    await expect(rejectBtn).toBeVisible();

    // Op type badge should be present
    const typeBadge = firstOp.locator('.op-item__type');
    await expect(typeBadge).toBeVisible();

    console.log(`Revision ops rendered: ${opCount} items with approve/reject buttons`);
  });

  test('Approve All → apply button enabled → apply → success', async ({ page }) => {
    await uploadMasterAndRevision(page, 'r2000_blocks.dxf', 'r2000_revision.dxf');

    // Wait for ops to load
    const opItems = page.locator('.revision-op-item');
    await expect(opItems.first()).toBeVisible({ timeout: 5_000 });

    // Click "Approve All"
    const approveAllBtn = page.locator('button').filter({ hasText: 'Approve All' });
    await expect(approveAllBtn).toBeVisible();
    await approveAllBtn.click();

    // Apply button should now be enabled (text pattern: "Apply N Approved Change(s)")
    const applyBtn = page.locator('button').filter({ hasText: /Apply.*Approved Change/ });
    await expect(applyBtn).toBeEnabled({ timeout: 5_000 });
    await applyBtn.click();

    // Wait for bundle download to appear (indicates apply succeeded)
    const bundleDownload = page.locator('.bundle-download');
    await expect(bundleDownload).toBeVisible({ timeout: APPLY_TIMEOUT });

    // Status text should confirm success
    const statusText = await page.locator('.bundle-download__status').textContent();
    expect(statusText).toMatch(/Run [0-9a-f]{8} · \d+ applied/);

    console.log(`Apply succeeded: ${statusText}`);
  });

  test('low-confidence text stays pending while eligible changes are approved', async ({ page }, testInfo) => {
    const source = testInfo.outputPath('issued.dxf');
    const revision = testInfo.outputPath('revised.dxf');
    for (const [file, text] of [[source, 'AAA'], [revision, 'ZZZ']]) {
      const groups = [0, 'SECTION', 2, 'ENTITIES', 0, 'TEXT', 5, '100', 8, '0',
        10, 0, 20, 0, 40, 2, 1, text];
      for (const [index, [x, y]] of [[100, 100], [-100, -100], [100, -100], [-100, 100]].entries()) {
        groups.push(0, 'CIRCLE', 5, (257 + index).toString(16), 8, '0', 10, x, 20, y, 40, 3);
      }
      if (file === revision) groups.push(0, 'LINE', 5, '110', 8, '0', 10, 90, 20, 90, 11, 98, 21, 95);
      fs.writeFileSync(file, [...groups, 0, 'ENDSEC', 0, 'EOF', ''].join('\n'));
    }
    await uploadMasterAndRevision(page, source, revision);
    const weak = page.getByTestId('revision-op-item').filter({hasText: 'Low match confidence'});
    await expect(weak.getByText('50%')).toBeVisible();
    await expect(weak.getByRole('button', {name: 'Approve', exact: true})).toBeDisabled();
    await page.getByRole('button', {name: 'Approve eligible changes'}).click();
    await expect(page.getByText('1 pending', {exact: true})).toBeVisible();
    await weak.getByRole('button', {name: 'Reject', exact: true}).click();
    await page.getByRole('button', {name: 'Apply 1 Approved Change', exact: true}).click();
    await expect(page.getByRole('button', {name: /Download Bundle/})).toBeVisible();
    await expect(page.locator('.bundle-download__status')).toContainText('1 applied');
  });

  test('download follows the displayed apply run and changing approvals clears it', async ({ page }) => {
    await uploadMasterAndRevision(page, 'r2000_blocks.dxf', 'r2000_revision.dxf');
    await page.getByRole('button', {name: 'Approve All', exact: true}).click();
    const apply = page.getByRole('button', {name: /Apply.*Approved Change/});
    const previousRuns = [];
    for (let i = 0; i < 2; i += 1) {
      const applied = page.waitForResponse(r => r.url().endsWith('/api/revision/apply'));
      await apply.click();
      const run = await (await applied).json();
      await expect(page.locator('.bundle-download__status')).toContainText(run.run_id);
      const transfer = page.waitForResponse(r => r.url().includes('/api/revision/download?'));
      const file = page.waitForEvent('download');
      await page.getByRole('button', {name: /Download Bundle/}).click();
      const response = await transfer;
      expect(new URL(response.url()).searchParams.get('run_id')).toBe(run.run_id);
      const download = await file;
      expect(download.suggestedFilename()).toBe(`revision-${run.run_id}.zip`);
      const archive = fs.readFileSync(await download.path());
      expect(run.apply_outcome).toBe('partial');
      await expect(page.locator('.bundle-download__hint')).toContainText('partial drawing');
      expect(archive.includes(Buffer.from(`master.partial.${run.run_id}.dxf`))).toBeTruthy();
      expect(archive.includes(Buffer.from('master.updated.'))).toBeFalsy();
      for (const prior of previousRuns) {
        expect(archive.includes(Buffer.from(`master.partial.${prior}.dxf`))).toBeFalsy();
      }
      previousRuns.push(run.run_id);
      await page.getByRole('button', {name: 'Review decisions'}).click();
    }
    await page.getByRole('button', {name: 'Reject All', exact: true}).click();
    await expect(page.getByRole('button', {name: /Download Bundle/})).toHaveCount(0);
  });

  test('Refine button visible in floating alignment bar', async ({ page }) => {
    await uploadMasterAndRevision(page, 'r2000_blocks.dxf', 'r2000_revision.dxf');

    // "Refine" button (formerly "Refine Alignment") lives in the floating top bar
    const floatBarTop = page.locator('.compare-float-bar--top');
    await expect(floatBarTop).toBeVisible({ timeout: 5_000 });

    const refineBtn = floatBarTop.locator('button').filter({ hasText: 'Refine' });
    await expect(refineBtn).toBeVisible();

    console.log('Refine button visible in floating alignment bar');
  });

  test('profile selector visible with options', async ({ page }) => {
    await page.goto('/');
    await expect(page.getByRole('heading', {name: /Upload a drawing/})).toBeVisible({ timeout: 15_000 });

    // Upload master
    await page.locator('[data-testid="file-upload-input"]').setInputFiles(path.join(DXF_ZOO, 'r2000_blocks.dxf'));
    await expect(
      page.locator('.message--system').filter({ hasText: 'Loaded' })
    ).toBeVisible({ timeout: 30_000 });

    // Switch to Compare tab
    const compareTab = page.locator('.preview__tab').filter({ hasText: 'Compare' });
    await compareTab.click();

    // Profile selector should be visible
    const profileSelect = page.locator('#profile-select');
    await expect(profileSelect).toBeVisible({ timeout: 5_000 });

    // Should have at least the default "All entities" option
    const options = profileSelect.locator('option');
    const optionCount = await options.count();
    expect(optionCount).toBeGreaterThanOrEqual(1);

    const firstOptionText = await options.first().textContent();
    expect(firstOptionText).toContain('All entities');

    // If "structural" profile exists, selecting it should show a hint
    if (optionCount > 1) {
      await profileSelect.selectOption({ index: 1 });
      const hint = page.locator('.input-group__hint');
      const hintCount = await hint.count();
      if (hintCount > 0) {
        const hintText = await hint.textContent();
        expect(hintText?.length).toBeGreaterThan(0);
        console.log(`Profile hint: ${hintText}`);
      }
    }

    console.log(`Profile selector: ${optionCount} option(s), first: "${firstOptionText}"`);
  });
});
