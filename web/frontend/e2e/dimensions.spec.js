// @ts-check
import { expect, test } from '@playwright/test';
import { readFile } from 'node:fs/promises';
import path from 'node:path';
import DxfParser from 'dxf-viewer/src/parser/DxfParser.js';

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
    await expect(panel.getByRole('status')).toContainText('Edit blocked');
    await expect(page.getByRole('button', { name: 'Approve & Apply' })).toHaveCount(0);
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

test('regenerate styled dimensions and reopen the approved DXF',
  { tag: '@seeded-workstation' }, async ({ page }, info) => {
    const sheet = path.resolve(import.meta.dirname, '../../../tests/fixtures/revision/dimensions/styled.dxf');
    await page.goto('/');
    await page.getByTestId('file-upload-input').setInputFiles(sheet);
    await expect(page.locator('.message--system').filter({ hasText: 'Loaded' })).toBeVisible({ timeout: 30000 });
    await page.getByTestId('chat-textarea').fill('scale 31 by 1.5 about (0,0)');
    await page.getByTestId('chat-send').click();
    await page.getByRole('button', { name: 'Review Selected' }).click();
    const panel = page.getByRole('region', { name: 'Dimension dependencies' });
    await expect(panel.getByText('Dimensions · 2 affected · 2 other checks')).toBeVisible();
    await expect(panel.getByText('Label “FIELD”')).toBeVisible();
    await expect(panel.getByText(/Saved style would change/)).toHaveCount(0);
    await expect(panel.getByText('120 → 180 Millimeters · Prints “180”')).toBeVisible();
    await expect(panel.getByText('120 → 180 Millimeters · Prints “FIELD”')).toBeVisible();
    await expect(panel.getByText(/may be stale/)).toHaveCount(0);
    await info.attach('Proposed dimensions', { body: await page.screenshot(), contentType: 'image/png' });
    const event = page.waitForEvent('download');
    await panel.getByRole('button', { name: 'Save dimension review' }).click();
    const file = info.outputPath('styled.json');
    await (await event).saveAs(file);
    await info.attach('styled.json', { path: file, contentType: 'application/json' });
    const report = JSON.parse(await readFile(file, 'utf8'));
    expect(report.dimensions[0].review).toEqual(['Source will change. Dimension graphics may be stale']);
    expect(report.dimensions[1]).toMatchObject({ sources: ['32'], impact: 'unrelated' });

    const applied = page.waitForResponse(r => r.url().endsWith('/api/v2/apply'));
    await page.getByRole('button', { name: 'Approve & Apply' }).click();
    const receipt = await (await applied).json();
    expect(receipt.data.dimension_updates).toMatchObject([
      { handle: '33', before: 120, after: 180, labels: ['180'] },
      { handle: '68', before: 120, after: 180, labels: ['FIELD'] },
    ]);
    const pending = page.waitForEvent('download');
    await page.getByRole('button', { name: 'Download Edited DXF' }).click();
    const dest = info.outputPath('regenerated.dxf');
    await (await pending).saveAs(dest);
    await info.attach('regenerated.dxf', { path: dest, contentType: 'application/dxf' });
    const doc = new DxfParser().parseSync(await readFile(dest, 'utf8'));
    const entity = handle => doc.entities.find(e => e.handle === handle);
    expect(entity('33')).toMatchObject({
      actualMeasurement: 180, styleName: 'Shop', text: '<>',
      anchorPoint: { x: 0, y: 15 }, linearOrAngularPoint1: { x: 0, y: 0 },
      linearOrAngularPoint2: { x: 180, y: 0 },
    });
    const graphics = handle => doc.blocks[entity(handle).block].entities;
    const label = handle => graphics(handle).find(e => e.type === 'MTEXT').text;
    expect(label('33')).toBe('180');
    expect(label('68')).toBe('FIELD');
    expect(label('48')).toBe('120');
    expect(graphics('33').filter(e => e.type === 'INSERT')).toMatchObject([
      { name: '_CLOSEDFILLED', xScale: 2.5, position: { x: 0, y: 15 } },
      { name: '_CLOSEDFILLED', xScale: 2.5, position: { x: 180, y: 15 } },
    ]);
  });
