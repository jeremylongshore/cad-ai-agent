// @ts-check
import { expect, test } from '@playwright/test';
import path from 'node:path';
import { readFile } from 'node:fs/promises';

const sets = path.resolve(import.meta.dirname, '../../../tests/fixtures/revision/xrefs');

test('review circular DXF references, remap a legacy path and verify the repaired set',
  { tag: '@seeded-workstation' }, async ({ page }, info) => {
    test.slow();
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    const list = page.waitForResponse(r => r.url().endsWith('/api/documents') && r.request().method() === 'GET');
    await page.goto('/');
    const initial = await list;
    const ids = body => body.documents.map(doc => doc.doc_id).sort();
    const before = ids(await initial.json());
    const auth = await initial.request().headerValue('authorization');
    const launcher = page.getByRole('button', { name: 'Check DXF references' });
    await launcher.click();
    const dialog = page.getByRole('dialog', { name: 'Check DXF references' });
    const archive = dialog.getByLabel(/Drawing ZIP/);
    const host = dialog.getByLabel('Host path in ZIP');
    const download = dialog.getByRole('button', { name: 'Download reference report' });
    async function check(status = 200) {
      const result = page.waitForResponse(r => r.url().endsWith('/api/xrefs') && r.request().method() === 'POST');
      await dialog.getByRole('button', { name: 'Check references' }).click();
      expect((await result).status()).toBe(status);
    }
    async function save(name) {
      const event = page.waitForEvent('download');
      await download.click();
      const file = info.outputPath(name);
      await (await event).saveAs(file);
      await info.attach(name, { path: file, contentType: 'application/json' });
      return JSON.parse(await readFile(file, 'utf8'));
    }

    await archive.setInputFiles(path.join(sets, 'circular.zip'));
    await host.fill('../site.dxf');
    await check(422);
    await expect(dialog.getByRole('alert')).toContainText('host path');
    await expect(download).toHaveCount(0);
    await host.fill('site.dxf');
    await check();
    await expect(dialog.getByText('Quantities are incomplete on Model.')).toBeVisible();
    await expect(dialog.getByRole('listitem')).toHaveCount(5);
    await expect(dialog.getByText('site.dxf → discipline/frame.dxf → steel/rail.dxf → site.dxf')).toBeVisible();
    const circular = await save('circular.json');
    expect(circular.quantity_gaps).toEqual({ Model: [2, 5, 7, 8, 9] });
    await info.attach('circular links', { body: await page.screenshot(), contentType: 'image/png' });

    const old = dialog.getByRole('listitem').filter({ hasText: 'absolute path' });
    await old.locator('summary').click();
    await old.getByRole('button', { name: 'Map recorded path' }).click();
    await expect(download).toHaveCount(0);
    await expect(dialog.getByLabel('Recorded path')).toHaveValue('C:\\Issued\\survey.dxf');
    await dialog.getByLabel('Path in ZIP', { exact: true }).fill('survey/rail.dxf');
    await check();
    await expect(dialog.getByText(/5 resolved · 4 unresolved/)).toBeVisible();
    const mapped = await save('remapped.json');
    expect(mapped.references[8]).toMatchObject({ target: 'survey/rail.dxf', remapped: true });

    await archive.setInputFiles(path.join(sets, 'repaired.zip'));
    await expect(download).toHaveCount(0);
    await expect(dialog.getByLabel('Recorded path')).toHaveCount(0);
    await page.setViewportSize({ width: 360, height: 740 });
    await check();
    await expect(dialog.getByRole('heading', { name: 'Reference coverage complete' })).toBeVisible();
    await expect(dialog.getByRole('listitem')).toHaveCount(5);
    const repaired = await save('repaired.json');
    expect(repaired).toMatchObject({ resolved: 4, excluded_overlays: 1, unresolved: 0 });
    expect(repaired.references[1].instance).toHaveLength(2);
    expect(repaired.references[3].instance).toHaveLength(1);
    expect(await dialog.evaluate(node => node.scrollWidth <= node.clientWidth)).toBe(true);
    await info.attach('repaired on mobile', { body: await page.screenshot(), contentType: 'image/png' });
    const overlay = dialog.getByRole('listitem').filter({ has: page.getByText('Survey', { exact: true }) });
    await overlay.locator('summary').click();
    await overlay.getByRole('button', { name: 'Mark block unloaded' }).click();
    await expect(download).toHaveCount(0);
    await check();
    await expect(dialog.getByText(/3 resolved · 1 unresolved/)).toBeVisible();
    const unloaded = await save('unloaded.json');
    expect(unloaded.references[4].status).toBe('unloaded');
    expect(unloaded.drawings).toHaveLength(3);
    await dialog.getByRole('button', { name: 'Include block' }).click();
    await expect(download).toHaveCount(0);
    await dialog.getByRole('button', { name: 'Close' }).click();
    await expect(dialog).toHaveCount(0);
    const after = await page.request.get(initial.url(), { headers: auth ? { Authorization: auth } : {} });
    expect(ids(await after.json())).toEqual(before);
    expect(errors).toEqual([]);
  });

test('inspect placed paths and compare a steel-only revision without editing the host',
  { tag: '@seeded-workstation' }, async ({ page }, info) => {
    test.slow();
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    const writes = [];
    page.on('request', req => {
      if (req.method() !== 'GET' && /\/api\/(documents|apply|edit)/.test(req.url())) writes.push(req.url());
    });
    await page.goto('/');
    await page.getByRole('button', { name: 'Check DXF references' }).click();
    const dialog = page.getByRole('dialog', { name: 'Check DXF references' });
    await dialog.getByLabel(/Drawing ZIP/).setInputFiles(path.join(sets, 'repaired.zip'));
    await dialog.getByLabel('Host path in ZIP').fill('site.dxf');
    await dialog.getByLabel('View and measure paths').check();
    const revision = dialog.getByLabel(/Revision ZIP/);
    const download = dialog.getByRole('button', { name: 'Download geometry report' });
    async function save(name) {
      const event = page.waitForEvent('download');
      await download.click();
      const file = info.outputPath(name);
      await (await event).saveAs(file);
      await info.attach(name, { path: file, contentType: 'application/json' });
      return JSON.parse(await readFile(file, 'utf8'));
    }

    await dialog.getByRole('button', { name: 'Measure paths' }).click();
    await expect(dialog.getByText('Original · 40.284271 millimeters')).toBeVisible({ timeout: 30000 });
    const plan = dialog.getByRole('img', { name: 'Placed paths in plan view' });
    await expect(plan.locator('polyline')).toHaveCount(3);
    await expect(plan.locator('polyline').first()).toHaveAttribute('points', '90,-206 90,-198');
    const single = await save('placed.json');
    expect(single.original.layouts[0].layer_lengths['0']).toBe(12);
    await revision.setInputFiles(path.join(sets, 'extended.zip'));
    await expect(download).toHaveCount(0);
    await dialog.getByRole('button', { name: 'Compare paths' }).click();
    await expect(dialog.getByText('Length change +6 millimeters')).toBeVisible({ timeout: 30000 });
    await expect(dialog.getByText('Changed source files · steel/rail.dxf')).toBeVisible();
    const changes = dialog.getByRole('button', { name: /^modified/ });
    await expect(changes).toHaveCount(2);
    await changes.first().click();
    await expect(dialog.getByText('XYZ · 90, 206, 0 → 90, 194, 0')).toBeVisible();
    const bounds = await plan.getAttribute('viewBox');
    await expect(plan.locator('polyline').first()).toHaveAttribute('points', '90,-206 90,-198');
    await expect(plan.locator('polyline').nth(1)).toHaveAttribute('points', '90,-206 90,-194');
    await dialog.getByRole('button', { name: 'Original', exact: true }).click();
    await expect(dialog.getByText('XYZ · 90, 206, 0 → 90, 198, 0')).toBeVisible();
    expect(await plan.getAttribute('viewBox')).toBe(bounds);
    await expect(plan.locator('polyline').first()).toHaveAttribute('points', '90,-206 90,-194');
    await plan.scrollIntoViewIfNeeded();
    await info.attach('focused overlay', { body: await page.screenshot(), contentType: 'image/png' });
    await changes.last().click();
    await expect(dialog.getByText('XYZ · 15, 18, 0 → 21, 18, 0')).toBeVisible();
    await dialog.getByRole('button', { name: 'Fit all paths' }).click();
    await plan.scrollIntoViewIfNeeded();
    await info.attach('steel revision', { body: await page.screenshot(), contentType: 'image/png' });
    const revised = await save('extended.json');
    expect(revised.changes[0].length_delta).toBe(6);
    expect(revised.original).toEqual(single.original);
    await dialog.getByLabel('Host layout').selectOption('Layout1');
    await expect(plan).toHaveCount(0);
    await dialog.getByLabel('Host layout').selectOption('Model');
    await page.setViewportSize({ width: 360, height: 740 });
    await revision.setInputFiles(path.join(sets, 'circular.zip'));
    await dialog.getByRole('button', { name: 'Compare paths' }).click();
    await expect(dialog.getByText('Change withheld')).toBeVisible({ timeout: 30000 });
    await expect(dialog.getByText('Incomplete path totals · Model')).toBeVisible();
    await expect(dialog.getByRole('button', { name: /^removed/ })).toHaveCount(0);
    expect(await dialog.evaluate(node => node.scrollWidth <= node.clientWidth)).toBe(true);
    await plan.scrollIntoViewIfNeeded();
    await info.attach('incomplete on phone', { body: await page.screenshot(), contentType: 'image/png' });
    const partial = await save('partial.json');
    expect(partial.changes[0].length_delta).toBeNull();
    expect(partial.complete).toBe(false);
    await dialog.getByRole('button', { name: 'Close' }).click();
    expect(writes).toEqual([]);
    expect(errors).toEqual([]);
  });

test('save a nested drawing set, edit its host and reopen both verified deliveries',
  { tag: '@seeded-workstation' }, async ({ page, browser }, info) => {
    test.slow();
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    const open = page.getByRole('button', { name: 'Check DXF references' });
    const check = page.getByRole('dialog', { name: 'Check DXF references' });
    const saved = page.getByRole('dialog', { name: 'Saved drawing set' });
    const setsButton = page.getByRole('button', { name: 'Review set for site.dxf' });
    async function exportSet(name) {
      const event = page.waitForEvent('download');
      await saved.getByRole('button', { name: 'Download verified ZIP' }).click();
      const file = info.outputPath(name);
      await (await event).saveAs(file);
      await info.attach(name, { path: file, contentType: 'application/zip' });
      return file;
    }
    await page.goto('/');
    await open.click();
    await check.getByLabel(/Drawing ZIP/).setInputFiles(path.join(sets, 'project.zip'));
    await check.getByLabel('Host path in ZIP').fill('site.dxf');
    await check.getByRole('button', { name: 'Check references' }).click();
    await expect(check.getByText('Files in this set (4)')).toBeVisible({ timeout: 30000 });
    await expect(check.getByText('unused.dxf')).toHaveCount(0);
    const saving = page.waitForResponse(r => r.url().endsWith('/api/xrefs/save') && r.request().method() === 'POST');
    await check.getByRole('button', { name: 'Save drawing set' }).click();
    const response = await saving;
    expect(response.status()).toBe(200);
    const doc = (await response.json()).document;
    const headers = { Authorization: await response.request().headerValue('authorization') };
    try {
      await expect(check.getByText(/Saved site.dxf/)).toBeVisible();
      await check.getByRole('button', { name: 'Close' }).click();
      await page.reload();
      await setsButton.click();
      await expect(saved.getByText('Original host')).toBeVisible({ timeout: 30000 });
      await exportSet('original-set.zip');
      await saved.getByRole('button', { name: 'Close' }).click();
      await page.getByRole('button', { name: 'site.dxf', exact: true }).click();
      await page.getByTestId('chat-textarea').fill('move 3E by (3, -2)');
      await page.getByTestId('chat-send').click();
      await page.getByRole('button', { name: 'Review Selected' }).click();
      const applied = page.waitForResponse(r => r.url().endsWith('/api/v2/apply'));
      await page.getByRole('button', { name: 'Approve & Apply' }).click();
      expect((await (await applied).json()).data.status).toBe('success');
      await page.getByRole('button', { name: 'Info', exact: true }).click();
      await setsButton.click({ timeout: 15000 });
      await expect(saved.getByText('Saved host revision')).toBeVisible({ timeout: 30000 });
      await info.attach('reviewed delivery', { body: await page.screenshot(), contentType: 'image/png' });
      const revised = await exportSet('working-set.zip');
      await saved.getByRole('button', { name: 'Original set' }).click();
      await expect(saved.getByText('Original host')).toBeVisible({ timeout: 30000 });
      await saved.getByRole('button', { name: 'Close' }).click();
      const recipient = await browser.newPage({ viewport: { width: 360, height: 740 } });
      try {
        await recipient.goto(page.url().split('?')[0]);
        await recipient.getByRole('button', { name: 'Check DXF references' }).click();
        await recipient.getByLabel(/Drawing ZIP/).setInputFiles(revised);
        await recipient.getByLabel('View and measure paths').check();
        await recipient.getByRole('button', { name: 'Measure paths' }).click();
        await expect(recipient.getByText('Original · 46.284271 millimeters')).toBeVisible({ timeout: 30000 });
        await expect(recipient.getByRole('img', { name: 'Placed paths in plan view' }).locator('polyline')).toHaveCount(4);
      } finally {
        await recipient.close();
      }
      expect(errors).toEqual([]);
    } finally {
      const removed = await page.request.delete('/api/documents/' + doc.doc_id, { headers });
      expect(removed.ok()).toBeTruthy();
    }
  });
