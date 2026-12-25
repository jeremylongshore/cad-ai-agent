// @ts-check
import { expect, test } from '@playwright/test';
import { readFile } from 'node:fs/promises';
import path from 'node:path';

test('review a changed dimension beside an identical locked survey line',
  { tag: '@seeded-workstation' }, async ({ page }, info) => {
    const sheet = path.resolve(import.meta.dirname, '../../../tests/fixtures/revision/dimensions/shop.dxf');
    const errors = [];
    page.on('pageerror', err => errors.push(err.message));
    await page.goto('/');
    await page.getByTestId('file-upload-input').setInputFiles(sheet);
    await expect(page.locator('.message--system').filter({ hasText: 'Loaded' })).toBeVisible({ timeout: 30000 });
    await page.getByTestId('chat-textarea').fill('move 31 by (3, -2)');
    await page.getByTestId('chat-send').click();
    await page.getByRole('button', { name: 'Review Selected' }).click();
    const panel = page.getByRole('region', { name: 'Dimension dependencies' });
    await expect(panel.getByText('Dimensions · 2 affected · 2 other checks')).toBeVisible();
    await expect(panel.getByText('Model · linear 33 · linked')).toBeVisible();
    await expect(panel.getByText('Saved style would change lines, arrows, labels')).toHaveCount(2);
    await expect(panel.getByText('Label “FIELD”')).toBeVisible();
    await expect(panel.getByRole('status')).toContainText('leaves dimension graphics unchanged');
    await info.attach('Affected dimensions', { body: await page.screenshot(), contentType: 'image/png' });
    await panel.getByText('Affected (2)').click();
    await panel.getByText('Needs review (2)').click();
    await expect(panel.getByText('Model · linear 5B · detached')).toBeVisible();
    await panel.getByText('Other links (2)').click();
    await expect(panel.getByText('Model · linear 49 · linked')).toBeVisible();
    await info.attach('Dimension review', { body: await page.screenshot(), contentType: 'image/png' });
    const event = page.waitForEvent('download');
    await panel.getByRole('button', { name: 'Save dimension review' }).click();
    const file = info.outputPath('dimensions.json');
    await (await event).saveAs(file);
    await info.attach('dimensions.json', { path: file, contentType: 'application/json' });
    const report = JSON.parse(await readFile(file, 'utf8'));
    expect(report.edited).toEqual(['31']);
    expect(report.dimensions[1]).toMatchObject({ handle: '49', sources: ['32'], impact: 'unrelated' });
    expect(report.dimensions[4]).toMatchObject({ kind: 'aligned', precision: 3 });
    expect(report.dimensions[5]).toMatchObject({ layout: 'Layout1', relation: 'detached' });
    expect(errors).toEqual([]);
  });

test('check explicitly styled dimensions without changing the source graphics',
  { tag: '@seeded-workstation' }, async ({ page }, info) => {
    const sheet = path.resolve(import.meta.dirname, '../../../tests/fixtures/revision/dimensions/styled.dxf');
    await page.goto('/');
    await page.getByTestId('file-upload-input').setInputFiles(sheet);
    await expect(page.locator('.message--system').filter({ hasText: 'Loaded' })).toBeVisible({ timeout: 30000 });
    await page.getByTestId('chat-textarea').fill('move 31 by (3, -2)');
    await page.getByTestId('chat-send').click();
    await page.getByRole('button', { name: 'Review Selected' }).click();
    const panel = page.getByRole('region', { name: 'Dimension dependencies' });
    await expect(panel.getByText('Dimensions · 2 affected · 2 other checks')).toBeVisible();
    await expect(panel.getByText('Label “FIELD”')).toBeVisible();
    await expect(panel.getByText(/Saved style would change/)).toHaveCount(0);
    const event = page.waitForEvent('download');
    await panel.getByRole('button', { name: 'Save dimension review' }).click();
    const file = info.outputPath('styled.json');
    await (await event).saveAs(file);
    await info.attach('styled.json', { path: file, contentType: 'application/json' });
    const report = JSON.parse(await readFile(file, 'utf8'));
    expect(report.dimensions[0].review).toEqual(['Source will change. Dimension graphics may be stale']);
    expect(report.dimensions[1]).toMatchObject({ sources: ['32'], impact: 'unrelated' });
  });
