// @ts-check
import { test, expect } from '@playwright/test';
import path from 'path';
import fs from 'fs';
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { dxfEntities } from './helpers/dxf-entities.js';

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

  test('keyboard decisions preserve weak text and deliver the approved line', { tag: '@seeded-workstation' }, async ({ page }, testInfo) => {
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
    const diff = page.waitForResponse(r => r.url().endsWith('/api/revision/diff'));
    await uploadMasterAndRevision(page, source, revision);
    const { ops } = await (await diff).json();
    const weakIndex = ops.findIndex(op => op.requires_force);
    expect(ops).toHaveLength(2);
    expect(weakIndex).toBeGreaterThanOrEqual(0);
    const otherIndex = 1 - weakIndex;
    const rows = page.getByTestId('revision-op-item');
    const weak = rows.nth(weakIndex);
    const eligible = rows.nth(otherIndex);
    await expect(weak.getByText('50%')).toBeVisible();
    await expect(weak.getByRole('button', {name: 'Approve', exact: true})).toBeDisabled();
    await page.getByRole('button', {name: 'Approve eligible changes'}).click();
    await expect(page.getByText('1 pending', {exact: true})).toBeVisible();
    await expect(page.getByRole('button', {name: 'Reject All'})).toBeEnabled();

    const decisions = [];
    page.on('request', req => {
      if (req.url().endsWith('/api/revision/approve')) decisions.push(req.postDataJSON().approvals);
    });
    async function decide(key, index, action) {
      const response = page.waitForResponse(r => r.url().endsWith('/api/revision/approve'));
      await page.keyboard.press(key);
      const decision = await response;
      const item = {op_id: ops[index].op_id, action};
      expect(decision.request().postDataJSON().approvals).toEqual([item]);
      expect(decision.ok()).toBe(true);
      const pressed = action === 'approve' ? 'Approved' : 'Rejected';
      const button = rows.nth(index).getByRole('button', {name: pressed, exact: true});
      await expect(button).toHaveAttribute('aria-pressed', 'true');
      await expect(button).toBeEnabled();
    }
    await rows.nth(0).focus();
    if (weakIndex === 1) await page.keyboard.press('ArrowDown');
    await expect(weak).toBeFocused();
    await page.keyboard.press('Space');
    await page.keyboard.press('Tab');
    await expect(weak.getByRole('button', {name: 'Reject', exact: true})).toBeFocused();
    await decide('Enter', weakIndex, 'reject');
    await expect(weak.getByRole('button', {name: 'Rejected', exact: true})).toBeFocused();
    await decide('Space', weakIndex, 'reject');
    await page.keyboard.press('Shift+Tab');
    await expect(weak).toBeFocused();
    await page.keyboard.press(otherIndex > weakIndex ? 'ArrowDown' : 'ArrowUp');
    await expect(eligible).toBeFocused();
    await decide('Enter', otherIndex, 'reject');
    await decide('Space', otherIndex, 'approve');
    await page.keyboard.press('Tab');
    await expect(eligible.getByRole('button', {name: 'Approved', exact: true})).toBeFocused();
    await decide('Space', otherIndex, 'approve');
    await page.keyboard.press('Tab');
    await decide('Enter', otherIndex, 'reject');
    await decide('Space', otherIndex, 'reject');
    await page.keyboard.press('Shift+Tab');
    await decide('Enter', otherIndex, 'approve');
    expect(decisions).toHaveLength(8);

    const receipt = page.waitForResponse(r => r.url().endsWith('/api/revision/apply'));
    await page.getByRole('button', {name: 'Apply 1 Approved Change', exact: true}).click();
    const run = await (await receipt).json();
    await expect(page.locator('.bundle-download__status')).toContainText(run.run_id);
    const file = page.waitForEvent('download');
    await page.getByRole('button', {name: /Download Bundle/}).click();
    const packet = testInfo.outputPath('keyboard-review.zip');
    await (await file).saveAs(packet);
    const bytes = fs.readFileSync(packet);
    expect(createHash('sha256').update(bytes).digest('hex')).toBe(run.bundle_sha256);
    const meta = JSON.parse(execFileSync('unzip', ['-p', packet, 'run_metadata.json'], {encoding: 'utf8'}));
    expect(meta.review.approval_set.decisions).toEqual(expect.arrayContaining([
      expect.objectContaining({op_id: ops[weakIndex].op_id, status: 'rejected'}),
      expect.objectContaining({op_id: ops[otherIndex].op_id, status: 'approved'}),
    ]));
    const native = execFileSync('unzip', ['-p', packet, meta.output_drawing.filename]);
    expect(createHash('sha256').update(native).digest('hex')).toBe(meta.output_drawing.sha256);
    const entities = dxfEntities(native);
    expect(entities.filter(e => e.type === 'TEXT')).toMatchObject([{5: '100', 1: 'AAA'}]);
    expect(entities.filter(e => e.type === 'CIRCLE')).toHaveLength(4);
    expect(entities.filter(e => e.type === 'LINE').map(e => [10, 20, 11, 21].map(code => Number(e[code]))))
      .toEqual([[90, 90, 98, 95]]);
    await testInfo.attach('keyboard-review.zip', {body: bytes, contentType: 'application/zip'});
    await testInfo.attach('keyboard-decisions.json', {body: JSON.stringify({decisions, run}), contentType: 'application/json'});
  });

  test('download follows the displayed partial run and changing approvals clears it', { tag: '@seeded-workstation' }, async ({ page }, testInfo) => {
    const source = testInfo.outputPath('master.dxf');
    const revision = testInfo.outputPath('revision.dxf');
    for (const file of [source, revision]) {
      const groups = [];
      // The added supplier reference needs its external file. The adjacent 3D line is self-contained.
      if (file === revision) groups.push(0, 'SECTION', 2, 'BLOCKS',
        0, 'BLOCK', 8, '0', 2, 'SUPPLIER', 70, 4, 10, 0, 20, 0, 30, 0, 3, 'SUPPLIER',
        1, 'supplier.dxf', 0, 'ENDBLK', 8, '0', 0, 'ENDSEC');
      groups.push(0, 'SECTION', 2, 'ENTITIES');
      for (const [i, x] of [0, 20, 60].entries()) {
        groups.push(0, 'LINE', 5, (256 + i).toString(16), 8, '0', 10, x, 20, 0, 11, x, 21, 10);
      }
      if (file === revision) groups.push(
        0, 'INSERT', 5, '110', 8, '0', 2, 'SUPPLIER', 10, 90, 20, 80,
        0, 'LINE', 5, '111', 8, 'FIELD-LINES', 10, 50, 20, 60, 30, -3, 11, 64, 21, 60, 31, 10);
      fs.writeFileSync(file, [...groups, 0, 'ENDSEC', 0, 'EOF', ''].join('\n'));
    }
    await uploadMasterAndRevision(page, source, revision);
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
      const packet = testInfo.outputPath(`partial-${run.run_id}.zip`);
      await download.saveAs(packet);
      const archive = fs.readFileSync(packet);
      expect(run).toMatchObject({apply_outcome: 'partial', success_count: 1, failure_count: 1});
      const native = execFileSync('unzip', ['-p', packet, `master.partial.${run.run_id}.dxf`]);
      const entities = dxfEntities(native);
      const fieldLine = entities.filter(e => e.type === 'LINE' && e[8] === 'FIELD-LINES');
      expect(fieldLine.map(e => [10, 20, 30, 11, 21, 31].map(code => Number(e[code]))))
        .toEqual([[50, 60, -3, 64, 60, 10]]);
      expect(entities.some(e => e.type === 'INSERT')).toBe(false);
      await testInfo.attach(`partial-${run.run_id}.zip`, {body: archive, contentType: 'application/zip'});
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
