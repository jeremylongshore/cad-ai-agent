import { expect, test } from '@playwright/test';
import { createHash } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import path from 'node:path';

const seeds = path.resolve(import.meta.dirname, '../../../tests/fixtures/revision/sheet_sets');

test('review ambiguous sheets across two original PDF sets', { tag: '@seeded-workstation' }, async ({ page }, info) => {
  const logs = [];
  page.on('pageerror', error => logs.push(error.message));
  const listing = page.waitForResponse(r => r.url().endsWith('/api/documents') && r.request().method() === 'GET');
  await page.goto('/');
  const initial = await listing;
  const ids = body => body.documents.map(d => d.doc_id).sort();
  const initialIds = ids(await initial.json());
  const token = await initial.request().headerValue('authorization');
  const headers = token ? { Authorization: token } : {};
  await page.getByRole('button', { name: 'Match sheet sets' }).click();
  const dialog = page.getByRole('dialog', { name: 'Match sheet sets' });
  const submit = async name => {
    const result = page.waitForResponse(r => r.url().endsWith('/api/sheet-matches'));
    await dialog.getByRole('button', { name }).click();
    return result;
  };
  const before = path.join(seeds, 'issued.pdf');
  const after = path.join(seeds, 'revised.pdf');
  await dialog.getByLabel('Before drawing').setInputFiles(before);
  await dialog.getByLabel('After drawing').setInputFiles({ name: 'broken.pdf', mimeType: 'application/pdf', buffer: Buffer.from('broken') });
  expect((await submit('Compare sheets')).status()).toBe(422);
  await expect(dialog.getByRole('alert')).toContainText('Could not read');
  await dialog.getByLabel('After drawing').setInputFiles(after);
  expect((await submit('Compare sheets')).status()).toBe(200);
  await expect(dialog.getByText('page:1 → page:3')).toBeVisible();
  await expect(dialog.getByText('Candidates: page:1, page:4', { exact: false }).first()).toBeVisible();
  await dialog.getByText('Match evidence').click();
  await expect(dialog.locator('details[open]')).toContainText('printed_content:');
  const confirm = async () => {
    await dialog.getByLabel('Before sheet', { exact: true }).selectOption('page:2');
    await dialog.getByLabel('After sheet', { exact: true }).selectOption('page:4');
    const response = await submit('Confirm pair');
    expect(response.status()).toBe(200);
    await expect(dialog.getByText('page:2 → page:4')).toBeVisible();
  };
  await confirm();
  expect((await submit('Undo pair')).status()).toBe(200);
  await expect(dialog.getByText('page:2 → page:4')).toHaveCount(0);
  await confirm();
  const download = page.waitForEvent('download');
  await dialog.getByRole('button', { name: 'Download sheet report' }).click();
  const reportPath = info.outputPath('sheet-matches.json');
  await (await download).saveAs(reportPath);
  const downloaded = await readFile(reportPath);
  const replay = await page.request.post('/api/sheet-matches', {
    headers,
    multipart: {
      before: { name: 'issued.pdf', mimeType: 'application/pdf', buffer: await readFile(before) },
      after: { name: 'revised.pdf', mimeType: 'application/pdf', buffer: await readFile(after) },
      pairs: JSON.stringify([['page:2', 'page:4']]),
    },
  });
  expect(replay.status()).toBe(200);
  expect(downloaded.equals(await replay.body())).toBe(true);
  const report = JSON.parse(downloaded.toString('utf8'));
  expect(report.matches.map(p => [p.before, p.after, p.method])).toEqual([
    ['page:2', 'page:4', 'reviewer'], ['page:1', 'page:3', 'automatic'],
  ]);
  expect(report.unresolved_after.map(p => p.sheet)).toEqual(['page:1', 'page:2']);
  for (const [file, manifest] of [[before, report.before], [after, report.after]]) {
    expect(manifest.source_sha256).toBe(createHash('sha256').update(await readFile(file)).digest('hex'));
    await info.attach(path.basename(file), { path: file, contentType: 'application/pdf' });
  }
  await info.attach('sheet-matches.json', { path: reportPath, contentType: 'application/json' });
  await info.attach('reviewed sheets', { body: await page.screenshot(), contentType: 'image/png' });
  await page.keyboard.press('Escape');
  await expect(dialog).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Match sheet sets' })).toBeFocused();
  const finalList = await page.request.get(initial.url(), { headers });
  expect(ids(await finalList.json())).toEqual(initialIds);
  expect(logs).toEqual([]);
});

test('hand off a saved sheet review and reopen it against the originals', { tag: '@seeded-workstation' }, async ({ page }, info) => {
  const list = page.waitForResponse(r => r.url().endsWith('/api/documents') && r.request().method() === 'GET');
  await page.goto('/');
  const token = await (await list).request().headerValue('authorization');
  const headers = token ? { Authorization: token } : {};
  const before = path.join(seeds, 'issued.pdf');
  const after = path.join(seeds, 'revised.pdf');
  const originals = {
    before: { name: 'issued.pdf', mimeType: 'application/pdf', buffer: await readFile(before) },
    after: { name: 'revised.pdf', mimeType: 'application/pdf', buffer: await readFile(after) },
  };
  const issued = await page.request.post('/api/sheet-matches', {
    headers, multipart: { ...originals, pairs: JSON.stringify([['page:2', 'page:4']]) },
  });
  expect(issued.status()).toBe(200);
  const saved = await issued.body();
  const savedFile = { name: 'handoff.json', mimeType: 'application/json', buffer: saved };
  const open = page.getByRole('button', { name: 'Match sheet sets' });
  const dialog = page.getByRole('dialog', { name: 'Match sheet sets' });
  async function submit(name) {
    const result = page.waitForResponse(r => r.url().endsWith('/api/sheet-matches'));
    await dialog.getByRole('button', { name }).click();
    return (await result).status();
  }
  async function download(name) {
    const wait = page.waitForEvent('download');
    await dialog.getByRole('button', { name: 'Download sheet report' }).click();
    const target = info.outputPath(name);
    await (await wait).saveAs(target);
    await info.attach(name, { path: target, contentType: 'application/json' });
    return target;
  }
  await open.click();
  await dialog.getByLabel('Before drawing').setInputFiles(before);
  await dialog.getByLabel('After drawing').setInputFiles(before);
  await dialog.getByLabel('Saved sheet report').setInputFiles(savedFile);
  expect(await submit('Verify and reopen report')).toBe(422);
  await expect(dialog.getByRole('alert')).toContainText('does not match the after drawing');
  await expect(dialog.getByRole('button', { name: 'Download sheet report' })).toHaveCount(0);
  await dialog.getByLabel('After drawing').setInputFiles({ ...originals.after, name: 'renamed.pdf' });
  expect(await submit('Verify and reopen report')).toBe(200);
  await expect(dialog.getByText('page:2 → page:4')).toBeVisible();
  const restored = await download('restored.json');
  expect((await readFile(restored)).equals(saved)).toBe(true);
  await dialog.getByRole('button', { name: 'Close', exact: true }).click();
  await open.click();
  await dialog.getByLabel('Before drawing').setInputFiles(before);
  await dialog.getByLabel('After drawing').setInputFiles(after);
  await dialog.getByLabel('Saved sheet report').setInputFiles(restored);
  expect(await submit('Verify and reopen report')).toBe(200);
  expect(await submit('Undo pair')).toBe(200);
  await expect(dialog.getByText('page:2 → page:4')).toHaveCount(0);
  await expect(dialog.getByText('page:1 → page:3')).toBeVisible();
  const updated = await download('reopened-after-undo.json');
  const automatic = await page.request.post('/api/sheet-matches', { headers, multipart: originals });
  expect(automatic.status()).toBe(200);
  expect((await readFile(updated)).equals(await automatic.body())).toBe(true);
  await info.attach('reopened review', { body: await page.screenshot(), contentType: 'image/png' });
});

test('match a changed slab sheet using reviewed PDF numbers and titles', { tag: '@seeded-workstation' }, async ({ page }, info) => {
  const root = path.resolve(import.meta.dirname, '../../..');
  const drawings = path.join(root, 'src/cad_dxf_agent/examples/slab');
  const labelFiles = path.join(root, 'tests/fixtures/pdf_review');
  const labels = prefix => ['number', 'title'].map(field => path.join(labelFiles, `${prefix}-sheet-${field}.json`));
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.goto('/');
  await page.getByRole('button', { name: 'Match sheet sets' }).click();
  const dialog = page.getByRole('dialog', { name: 'Match sheet sets' });
  const before = dialog.getByLabel('Before reviewed labels');
  const after = dialog.getByLabel('After reviewed labels');
  async function submit(name) {
    const completed = page.waitForResponse(r => r.url().endsWith('/api/sheet-matches'));
    await dialog.getByRole('button', { name, exact: true }).click();
    return await completed;
  }
  await dialog.getByLabel('Before drawing').setInputFiles(path.join(drawings, 'slab.pdf'));
  await dialog.getByLabel('After drawing').setInputFiles(path.join(drawings, 'addendum.pdf'));
  await before.setInputFiles(labels('addendum'));
  expect((await submit('Compare sheets')).status()).toBe(422);
  await expect(dialog.getByRole('alert')).toContainText('different source revision');
  await before.setInputFiles(labels('issued'));
  await after.setInputFiles(labels('addendum'));
  expect((await submit('Compare sheets')).status()).toBe(200);
  await expect(dialog.getByText('page:1 → page:2')).toBeVisible();
  await expect(dialog.getByText('sheet title: Slab plan with two openings → Revised slab and openings')).toBeVisible();
  await dialog.getByText('Match evidence').click();
  await expect(dialog.locator('details[open]')).toContainText('sheet_number:s-101');
  await dialog.getByLabel('Before sheet', { exact: true }).selectOption('page:1');
  await dialog.getByLabel('After sheet', { exact: true }).selectOption('page:2');
  expect((await submit('Confirm pair')).status()).toBe(200);
  expect((await submit('Undo pair')).status()).toBe(200);
  const downloading = page.waitForEvent('download');
  await dialog.getByRole('button', { name: 'Download sheet report' }).click();
  const output = info.outputPath('reviewed-label-matches.json');
  await (await downloading).saveAs(output);
  await info.attach('reviewed-label-matches.json', { path: output, contentType: 'application/json' });
  const report = JSON.parse(await readFile(output));
  expect(report.matches[0].method).toBe('automatic');
  expect(report.before.sheets[0].reviewed_labels).toHaveLength(2);
  expect(report.after.sheets[1].reviewed_labels).toHaveLength(2);
  await dialog.getByLabel('Before drawing').setInputFiles(path.join(seeds, 'issued.pdf'));
  expect(await before.evaluate(input => input.files.length)).toBe(0);
  expect(await after.evaluate(input => input.files.length)).toBe(2);
  await expect(dialog.getByRole('button', { name: 'Download sheet report' })).toHaveCount(0);
  await dialog.getByRole('button', { name: 'Clear after labels' }).click();
  expect(await after.evaluate(input => input.files.length)).toBe(0);
  expect(errors).toEqual([]);
});
