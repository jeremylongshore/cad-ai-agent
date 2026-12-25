// @ts-check
import { expect, test } from '@playwright/test';
import { createHash } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import path from 'node:path';
import DxfParser from 'dxf-viewer/src/parser/DxfParser.js';

const sheet = path.resolve(import.meta.dirname, '../../../tests/fixtures/revision/title_blocks/sheets.dxf');

async function openTable(page) {
  await page.goto('/');
  const upload = page.waitForResponse(r => r.url().endsWith('/api/upload'));
  await page.getByTestId('file-upload-input').setInputFiles(sheet);
  const { session_id } = await (await upload).json();
  await page.getByRole('button', { name: 'Info', exact: true }).click();
  await page.getByRole('button', { name: 'Revision table', exact: true }).click();
  const dialog = page.getByRole('dialog', { name: 'Revision table' });
  await expect(dialog.getByLabel('Sheet and revision source')).toBeVisible();
  return { dialog, session_id };
}

async function entry(dialog, revision) {
  for (const [field, value] of Object.entries({
    Revision: revision, 'Issue date': '2026-12-25', Description: 'Coordination update', Initials: 'JD',
  })) await dialog.getByLabel(field, { exact: true }).fill(value);
  await dialog.getByRole('button', { name: 'Preview row' }).click();
}

async function download(page, dialog, title, filename, info) {
  const event = page.waitForEvent('download');
  await dialog.getByRole('button', { name: title }).click();
  const file = info.outputPath(filename);
  await (await event).saveAs(file);
  await info.attach(filename, { path: file, contentType: 'application/json' });
  return file;
}

async function checkSource(page, session_id, report) {
  const response = await page.request.get('/api/dxf', { params: { session_id, type: 'original' } });
  expect(response.ok()).toBe(true);
  const bytes = await response.body();
  expect(bytes.equals(await readFile(sheet))).toBe(true);
  expect(createHash('sha256').update(bytes).digest('hex')).toBe(report.source_sha256);
  const doc = new DxfParser().parseSync(bytes.toString());
  const entities = [...doc.entities, ...Object.values(doc.blocks).flatMap(block => block.entities || [])];
  for (const cell of report.current.flat()) {
    const native = entities.find(e => e.handle === cell.handle);
    expect(native).toMatchObject({ type: cell.entity, text: cell.text, layer: cell.layer });
    if (cell.entity === 'ATTRIB') expect(native.tag).toBe(cell.key);
  }
  expect(entities.find(e => e.handle === '5F').text).toBe('B');
  expect(entities.find(e => e.handle === '50').text).toBe('');
}

test('reuse a revision template across two sheets without changing either title block',
  { tag: '@seeded-workstation' }, async ({ page }, info) => {
    const { dialog, session_id } = await openTable(page);
    const source = dialog.getByLabel('Sheet and revision source');
    await source.selectOption({ label: 'A-101 · ISSUE_BOX · 4D' });
    await entry(dialog, 'C');
    await expect(dialog.getByRole('status')).toHaveText('A-101 · Row 2');
    const template = await download(page, dialog, 'Save template', 'revision-template.json', info);
    await source.selectOption({ label: 'A-102 · ISSUE_BOX · 5C' });
    await expect(dialog.getByRole('status')).toHaveCount(0);
    await dialog.getByLabel('Load template').setInputFiles(template);
    await expect(dialog.getByText(/Saved mapping loaded/)).toBeVisible();
    await entry(dialog, 'B');
    await expect(dialog.getByRole('alert')).toContainText('Duplicate revision B');
    await entry(dialog, 'C');
    await expect(dialog.getByRole('status')).toHaveText('A-102 · Row 3');
    await expect(dialog.getByText('Blank cells 60, 63, 66, 69')).toBeVisible();
    await info.attach('Mapped instance', { body: await page.screenshot(), contentType: 'image/png' });
    const file = await download(page, dialog, 'Save preview', 'table-block.json', info);
    const report = JSON.parse(await readFile(file, 'utf8'));
    expect(report.destination).toBe(3);
    expect(report.template).toEqual(JSON.parse(await readFile(template, 'utf8')));
    await checkSource(page, session_id, report);
    await dialog.getByLabel('Revision', { exact: true }).fill('D');
    await expect(dialog.getByRole('button', { name: 'Save preview' })).toHaveCount(0);
    await dialog.getByRole('button', { name: 'Close' }).click();
    await expect(page.getByRole('button', { name: 'Revision table' })).toBeFocused();
  });

test('map sheet-local TEXT and MTEXT revision rows on a narrow workstation',
  { tag: '@seeded-workstation' }, async ({ page }, info) => {
    await page.setViewportSize({ width: 360, height: 780 });
    const { dialog, session_id } = await openTable(page);
    await dialog.getByLabel('Sheet and revision source').selectOption({ label: 'Grid · Sheet text · text' });
    await dialog.getByRole('button', { name: 'Add row' }).click();
    const fields = ['Revision', 'Issue date', 'Description', 'Initials'];
    for (let i = 0; i < 8; i++) {
      await dialog.getByLabel(`Row ${1 + Math.floor(i / 4)} ${fields[i % 4]}`).fill((124 + i).toString(16).toUpperCase());
    }
    await entry(dialog, 'B');
    await expect(dialog.getByRole('status')).toHaveText('Grid · Row 2');
    await expect(dialog.getByText('Blank cells 80, 81, 82, 83')).toBeVisible();
    expect(await dialog.evaluate(e => e.scrollWidth <= e.clientWidth)).toBe(true);
    await info.attach('Grid proposal', { body: await page.screenshot(), contentType: 'image/png' });
    const file = await download(page, dialog, 'Save preview', 'table-grid.json', info);
    const report = JSON.parse(await readFile(file, 'utf8'));
    expect(report.current[1].map(c => c.entity)).toEqual(['TEXT', 'TEXT', 'MTEXT', 'TEXT']);
    await checkSource(page, session_id, report);
  });
