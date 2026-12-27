// @ts-check
import { expect, test } from '@playwright/test';
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import path from 'node:path';
import DxfParser from 'dxf-viewer/src/parser/DxfParser.js';

const sheet = path.resolve(import.meta.dirname, '../../../tests/fixtures/revision/title_blocks/sheets.dxf');

async function openTable(page, source = sheet) {
  await page.goto('/');
  await expect(page.getByTestId('file-upload-input')).toBeAttached();
  await expect(page.getByRole('button', { name: 'Revision table' })).toHaveCount(0);
  const upload = page.waitForResponse(r => r.url().endsWith('/api/upload'));
  await page.getByTestId('file-upload-input').setInputFiles(source);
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
  await info.attach(filename, { path: file, contentType: filename.endsWith('.json') ? 'application/json' : 'application/octet-stream' });
  return file;
}

async function checkSource(page, session_id, report, source = sheet) {
  const response = await page.request.get('/api/dxf', { params: { session_id, type: 'original' } });
  expect(response.ok()).toBe(true);
  const bytes = await response.body();
  expect(bytes.equals(await readFile(source))).toBe(true);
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
    await approve(page, dialog, report, file, info);
    await dialog.getByLabel('Revision', { exact: true }).fill('D');
    await expect(dialog.getByRole('button', { name: 'Save preview' })).toHaveCount(0);
    await dialog.getByRole('button', { name: 'Close' }).click();
    const table = page.getByRole('button', { name: 'Revision table' });
    await expect(table).toBeFocused();
    await table.click();
    const issued = dialog.getByText('Issued A-102 · Row 3');
    await expect(issued).toBeVisible();
    await dialog.getByRole('button', { name: 'Close' }).click();

    // A new DXF session must not inherit the previous session's delivery.
    async function replace(file) {
      const chooser = page.waitForEvent('filechooser');
      await page.getByRole('button', { name: 'Replace file' }).click();
      const upload = page.waitForResponse(r => r.url().endsWith('/api/upload'));
      await (await chooser).setFiles(file);
      const response = await upload;
      expect(response.ok()).toBeTruthy();
      expect((await response.json()).session_id).not.toBe(session_id);
      await page.getByRole('button', { name: 'Info', exact: true }).click();
    }
    await replace({ name: 'next.dxf', mimeType: 'application/dxf', buffer: await readFile(sheet) });
    await table.click();
    await expect(source).toBeVisible();
    await expect(issued).toHaveCount(0);
    await dialog.getByRole('button', { name: 'Close' }).click();

    await replace(path.resolve(import.meta.dirname, '../../../src/cad_dxf_agent/examples/slab/addendum.pdf'));
    const warning = page.getByText('Whole-drawing takeoff requires a review of the source PDF.');
    await expect(page.locator('.file-info__name')).toHaveText('addendum.pdf');
    await expect(warning).toHaveCount(0);
    await expect(table).toHaveCount(0);

    await replace(path.resolve(import.meta.dirname, '../../../tests/fixtures/revision/footprint/piping-scan.pdf'));
    await expect(warning).toBeVisible();
    await expect(table).toHaveCount(0);
  });

test('map sheet-local TEXT and MTEXT revision rows on a narrow workstation',
  { tag: '@seeded-workstation' }, async ({ page }, info) => {
    await page.setViewportSize({ width: 360, height: 780 });
    const { dialog, session_id } = await openTable(page);
    await dialog.getByLabel('Sheet and revision source').selectOption({ label: 'Grid · Sheet text · text' });
    await expect(dialog.getByText(/Grid detected/)).toBeVisible();
    await dialog.getByRole('button', { name: 'Remove last row' }).click();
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
    await approve(page, dialog, report, file, info);
  });

test('detect five revision rows and issue only the fourth row on the selected sheet',
  { tag: '@seeded-workstation' }, async ({ page }, info) => {
    const source = path.join(path.dirname(sheet), 'register.dxf');
    const { dialog, session_id } = await openTable(page, source);
    await dialog.getByLabel('Sheet and revision source').selectOption({ label: 'Register · Sheet text · text' });
    await expect(dialog.getByText(/Grid detected/)).toBeVisible();
    await expect(dialog.getByLabel('Row 1 Revision')).toHaveValue('AD');
    await expect(dialog.getByLabel('Row 5 Initials')).toHaveValue('9A');
    await dialog.getByRole('button', { name: 'Reverse order' }).click();
    await entry(dialog, 'D');
    await expect(dialog.getByText(/Map every grid row/)).toBeVisible();
    await expect(dialog.getByRole('button', { name: 'Approve and issue copy' })).toHaveCount(0);
    await dialog.getByRole('button', { name: 'Reverse order' }).click();
    await entry(dialog, 'D');
    await expect(dialog.getByRole('status')).toHaveText('Register · Row 4');
    await expect(dialog.getByText('Blank cells A1, A0, 9F, 9E')).toBeVisible();
    const file = await download(page, dialog, 'Save preview', 'register.json', info);
    const report = JSON.parse(await readFile(file, 'utf8'));
    expect(report.current.map(row => row[0].text)).toEqual(['A', 'B', 'C', '', '']);
    await checkSource(page, session_id, report, source);
    const member = await approve(page, dialog, report, file, info);
    const doc = new DxfParser().parseSync(member('issue/issued.dxf').toString());
    const register = doc.blocks['*Paper_Space2'].entities;
    expect(['AD', 'A9', 'A5', 'A1', '9D'].map(h => register.find(e => e.handle === h).text))
      .toEqual(['A', 'B', 'C', 'D', '']);
    await checkSource(page, session_id, report, source);
  });

async function approve(page, dialog, report, file, info) {
  const issue = dialog.getByRole('button', { name: 'Approve and issue copy' });
  await expect(issue).toBeDisabled();
  await dialog.getByLabel('Reviewer name').fill('Seeded operator');
  await issue.click();
  const delivery = dialog.getByRole('region', { name: 'Last issued copy' });
  await expect(delivery).toContainText('Issued ' + report.selection.layout + ' · Row ' + report.destination, { timeout: 30000 });
  await expect(delivery).toContainText('Seeded operator');
  await expect(delivery).toContainText('Blank → Coordination update');
  expect(await dialog.evaluate(e => e.scrollWidth <= e.clientWidth)).toBe(true);
  await info.attach('Issued fields', { body: await page.screenshot(), contentType: 'image/png' });
  const packet = await download(page, dialog, 'Download issue ZIP', 'issue.zip', info);
  const drawing = await download(page, dialog, 'Download issued DXF', 'issued.dxf', info);
  const member = name => execFileSync('unzip', ['-p', packet, name]);
  expect(member('issue/preview.json').equals(await readFile(file))).toBe(true);
  expect(member('issue/issued.dxf').equals(await readFile(drawing))).toBe(true);
  const receipt = JSON.parse(member('issue/receipt.json').toString());
  expect(receipt.output_sha256).toBe(createHash('sha256').update(await readFile(drawing)).digest('hex'));
  if (report.kind === 'framed') {
    expect(new Set(receipt.changes.map(c => c.handle)).size).toBe(4);
    expect(report.current[report.destination - 1].every(c => !c.handle)).toBe(true);
  } else {
    expect(receipt.changes.map(c => c.handle)).toEqual(report.current[report.destination - 1].map(c => c.handle));
  }
  const doc = new DxfParser().parseSync((await readFile(drawing)).toString());
  const entities = [...doc.entities, ...Object.values(doc.blocks).flatMap(b => b.entities || [])];
  for (const change of receipt.changes) {
    expect(entities.find(e => e.handle === change.handle).text).toBe(change.after);
  }
  return member;
}

test('a failed retry keeps the earlier approved bytes available', { tag: '@seeded-workstation' }, async ({ page }, info) => {
  const { dialog } = await openTable(page);
  await dialog.getByLabel('Sheet and revision source').selectOption({ label: 'A-101 · ISSUE_BOX · 4D' });
  await entry(dialog, 'C');
  const file = await download(page, dialog, 'Save preview', 'first.json', info);
  const member = await approve(page, dialog, JSON.parse(await readFile(file, 'utf8')), file, info);
  await page.route('**/api/revision-table/issue', route => route.fulfill({
    status: 409, json: { detail: 'Drawing or preview changed. Review the row again.' },
  }));
  await dialog.getByRole('button', { name: 'Approve and issue copy' }).click();
  await expect(dialog.getByRole('alert')).toContainText('Review the row again');
  const again = await download(page, dialog, 'Download issued DXF', 'again.dxf', info);
  expect(member('issue/issued.dxf').equals(await readFile(again))).toBe(true);
  await dialog.getByLabel('Revision', { exact: true }).fill('D');
  await expect(dialog.getByRole('button', { name: 'Approve and issue copy' })).toHaveCount(0);
  await expect(dialog.getByText('Issued A-101 · Row 2')).toBeVisible();
  // Replaying the earlier successful ZIP against a different proposal must also fail.
  await page.unroute('**/api/revision-table/issue');
  const old = await readFile(info.outputPath('issue.zip'));
  await page.route('**/api/revision-table/issue', route => route.fulfill({ body: old, contentType: 'application/zip' }));
  await dialog.getByRole('button', { name: 'Preview row' }).click();
  await dialog.getByLabel('Reviewer name').fill('Seeded operator');
  await dialog.getByRole('button', { name: 'Approve and issue copy' }).click();
  await expect(dialog.getByRole('alert')).toContainText('No download was accepted');
  await expect(dialog.getByText('Issued A-101 · Row 2')).toBeVisible();
});

test('choose the published partial output and retain its successful edit', { tag: '@seeded-workstation' }, async ({ page }, info) => {
  test.setTimeout(120000);
  const { dialog } = await openTable(page);
  await dialog.getByRole('button', { name: 'Close' }).click();
  await page.getByRole('button', { name: 'Hide Info', exact: true }).click();
  const groups = (...args) => args.join('\n') + '\n';
  const revision = (await readFile(sheet, 'utf8')).replace(/\r\n/g, '\n')
    .replace('BLOCKS\n', 'BLOCKS\n' + groups(0, 'BLOCK', 8, '0', 2, 'SUPPLIER', 70, 4, 10, 0, 20, 0, 30, 0,
      3, 'SUPPLIER', 1, 'supplier.dxf', 0, 'ENDBLK', 8, '0'))
    .replace('ENTITIES\n', 'ENTITIES\n' + groups(0, 'INSERT', 5, '110', 8, '0', 2, 'SUPPLIER', 10, 90, 20, 80,
      0, 'LINE', 5, '111', 8, 'FIELD-LINES', 10, 50, 20, 60, 30, -3, 11, 64, 21, 60, 31, 10));
  await page.locator('.preview__tab').filter({ hasText: 'Compare' }).click();
  await page.locator('input#revision-upload').setInputFiles({ name: 'revision.dxf', mimeType: 'application/dxf', buffer: Buffer.from(revision) });
  // Auto-approved rows already enable Apply. Hold the new decision until
  // the user would have had time to click with the previous review token.
  const approveAll = page.getByRole('button', { name: 'Approve All', exact: true });
  const apply = page.getByRole('button', { name: /Apply.*Approved Change/ });
  const decision = page.waitForResponse(r => r.url().endsWith('/api/revision/approve'));
  const requested = page.waitForRequest(r => r.url().endsWith('/api/revision/approve'));
  let release;
  const hold = new Promise(resolve => { release = resolve; });
  await page.route('**/api/revision/approve', async route => {
    const response = await route.fetch();
    await hold;
    await route.fulfill({ response });
  }, { times: 1 });
  await expect(apply).toBeEnabled({ timeout: 30000 });
  await approveAll.click();
  await requested;
  try {
    await expect(apply).toBeDisabled();
    await expect(approveAll).toBeDisabled();
    await expect(page.getByRole('button', { name: 'Reject All', exact: true })).toBeDisabled();
  } finally {
    release();
  }
  const latest = await (await decision).json();
  expect(latest.review_token).not.toBe((await requested).postDataJSON().review_token);
  const applied = page.waitForResponse(r => r.url().endsWith('/api/revision/apply'));
  await apply.click();
  const response = await applied;
  expect(response.request().postDataJSON().review_token).toBe(latest.review_token);
  expect(response.ok()).toBeTruthy();
  const run = await response.json();
  expect(run.apply_outcome).toBe('partial');
  await page.getByRole('button', { name: 'Info', exact: true }).click();
  await page.getByRole('button', { name: 'Revision table', exact: true }).click();
  await dialog.getByLabel('Drawing to issue').selectOption('run');
  await expect(dialog.getByText(/1 applied · 1 failed/)).toBeVisible();
  await dialog.getByLabel('Sheet and revision source').selectOption({ label: 'A-102 · ISSUE_BOX · 5C' });
  await entry(dialog, 'C');
  const file = await download(page, dialog, 'Save preview', 'partial.json', info);
  const member = await approve(page, dialog, JSON.parse(await readFile(file, 'utf8')), file, info);
  const record = JSON.parse(member('revision-run.json').toString());
  expect(record).toMatchObject({ run_id: run.run_id, outcome: 'partial', bundle_sha256: run.bundle_sha256 });
  expect(record.operations.map(op => op.success).sort()).toEqual([false, true]);
  const doc = new DxfParser().parseSync(member('issue/issued.dxf').toString());
  expect(doc.entities.find(e => e.layer === 'FIELD-LINES').vertices[1]).toMatchObject({ x: 64, y: 60, z: 10 });
});

test('issue a referenced set after editing a dimension and reopen the recipient ZIP',
  { tag: '@seeded-workstation' }, async ({ page, browser }, info) => {
    test.slow();
    const archive = path.resolve(import.meta.dirname, '../../../tests/fixtures/revision/xrefs/combined.zip');
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.goto('/');
    await page.getByRole('button', { name: 'Check DXF references' }).click();
    const check = page.getByRole('dialog', { name: 'Check DXF references' });
    await check.getByLabel(/Drawing ZIP/).setInputFiles(archive);
    await check.getByLabel('Host path in ZIP').fill('host.dxf');
    await check.getByRole('button', { name: 'Check references' }).click();
    await expect(check.getByText('Files in this set (4)')).toBeVisible({ timeout: 45000 });
    const save = page.waitForResponse(r => r.url().endsWith('/api/xrefs/save') && r.request().method() === 'POST');
    await check.getByRole('button', { name: 'Save drawing set' }).click();
    const response = await save;
    expect(response.ok()).toBeTruthy();
    const doc = (await response.json()).document;
    const headers = { Authorization: await response.request().headerValue('authorization') };
    try {
      await expect(check.getByText(/Saved host.dxf/)).toBeVisible();
      await check.getByRole('button', { name: 'Close' }).click();
      await page.reload();
      await page.getByRole('button', { name: 'host.dxf', exact: true }).click();
      await page.getByTestId('chat-textarea').fill('scale 84 by 2 about (0,0)');
      await page.getByTestId('chat-send').click();
      await page.getByRole('button', { name: 'Review Selected' }).click();
      await expect(page.getByText('75 → 150 Millimeters · Prints “150”')).toBeVisible();
      await page.getByRole('button', { name: 'Approve & Apply' }).click();
      await download(page, page, 'Save dimension receipt', 'dimension-receipt.json', info);
      await page.getByRole('button', { name: 'Info', exact: true }).click();
      await page.getByRole('button', { name: 'Revision table', exact: true }).click();
      const dialog = page.getByRole('dialog', { name: 'Revision table' });
      await dialog.getByLabel('Sheet and revision source').selectOption({ label: 'A-102 · ISSUE_BOX · 5C' });
      await entry(dialog, 'C');
      await expect(dialog.getByText(/Verified set · 4 resolved · 1 nested/)).toBeVisible({ timeout: 60000 });
      await info.attach('Reviewed set', { body: await page.screenshot(), contentType: 'image/png' });
      await dialog.getByLabel('Reviewer name').fill('Seeded operator');
      const attempt = page.waitForResponse(r => r.url().endsWith('/api/revision-table/issue'));
      await dialog.getByRole('button', { name: 'Approve and issue copy' }).click();
      const issued = await attempt;
      expect(issued.status()).toBe(200);
      await expect(dialog.getByText('Issued A-102 · Row 3')).toBeVisible({ timeout: 30000 });
      await expect(dialog.getByRole('button', { name: 'Download issued DXF' })).toHaveCount(0);
      const packet = await download(page, dialog, 'Download issue ZIP', 'issue.zip', info);
      const set = await download(page, dialog, 'Download issued drawing set', 'issued-set.zip', info);
      const retry = await page.request.post('/api/revision-table/issue', { headers, data: issued.request().postDataJSON() });
      expect(retry.status()).toBe(200);
      expect((await retry.body()).equals(await readFile(packet))).toBe(true);
      const extract = (file, name) => execFileSync('unzip', ['-p', file, name], { maxBuffer: 25 * 1024 * 1024 });
      const native = extract(set, 'host.dxf');
      expect(native.equals(extract(packet, 'issue/issued.dxf'))).toBe(true);
      const parsed = new DxfParser().parseSync(native.toString());
      const dimension = parsed.entities.find(e => e.handle === '8B');
      expect(dimension.actualMeasurement).toBe(150);
      expect(parsed.blocks[dimension.block].entities.find(e => e.type === 'MTEXT').text).toBe('150');
      const attrs = parsed.blocks['*Paper_Space0'].entities;
      expect(attrs.find(e => e.handle === '60').text).toBe('C');
      expect(attrs.find(e => e.handle === '5F').text).toBe('B');
      for (const child of ['discipline/frame.dxf', 'steel/rail.dxf', 'survey/rail.dxf']) {
        expect(extract(set, child).equals(extract(archive, child))).toBe(true);
      }
      const recipient = await browser.newPage();
      try {
        await recipient.goto(page.url().split('?')[0]);
        await recipient.getByRole('button', { name: 'Check DXF references' }).click();
        await recipient.getByLabel(/Drawing ZIP/).setInputFiles(set);
        await recipient.getByRole('button', { name: 'Check references' }).click();
        await expect(recipient.getByText('Files in this set (4)')).toBeVisible({ timeout: 45000 });
        await info.attach('Recipient set', { body: await recipient.screenshot(), contentType: 'image/png' });
      } finally {
        await recipient.close();
      }
      expect(errors).toEqual([]);
    } finally {
      expect((await page.request.delete('/api/documents/' + doc.doc_id, { headers })).ok()).toBe(true);
    }
  });

test('compare native table snapshots on a narrow screen without issuing a row',
  { tag: '@seeded-workstation' }, async ({ page }, info) => {
    await page.setViewportSize({ width: 360, height: 780 });
    const errors = [];
    page.on('pageerror', e => errors.push(e.message));
    const open = async state => {
      const source = path.join(path.dirname(sheet), 'native-' + state + '.dxf');
      const { dialog, session_id } = await openTable(page, source);
      await dialog.getByLabel('Sheet and revision source').selectOption({ label: 'A-301 · Native table · 34' });
      await expect(dialog.getByText('Read-only · 5 rows × 4 columns')).toBeVisible();
      await expect(dialog.getByText(/Issue one row/)).toHaveCount(0);
      const grid = dialog.getByRole('region', { name: 'Embedded cell values' });
      const row = grid.getByRole('rowheader', { name: 'R3' });
      const left = (await row.boundingBox()).x;
      await grid.evaluate(el => { el.scrollLeft = el.scrollWidth; });
      expect(Math.abs((await row.boundingBox()).x - left)).toBeLessThan(1);
      await grid.evaluate(el => { el.scrollLeft = 0; });
      await expect(dialog.getByRole('button', { name: 'Preview row' })).toHaveCount(0);
      await expect(dialog.getByRole('button', { name: 'Approve and issue copy' })).toHaveCount(0);
      const bytes = await readFile(source);
      const working = await page.request.get('/api/dxf', { params: { session_id, type: 'original' } });
      expect((await working.body()).equals(bytes)).toBe(true);
      return { dialog, digest: createHash('sha256').update(bytes).digest('hex') };
    };
    const before = await open('issued');
    await expect(before.dialog.getByRole('cell', { name: 'merged' })).toHaveCount(3);
    await expect(before.dialog.getByRole('cell', { name: 'blank' })).toHaveCount(4);
    const snapshot = await download(page, before.dialog, 'Save table snapshot', 'native-issued.json', info);
    const prior = JSON.parse(await readFile(snapshot, 'utf8'));
    expect(prior.source_sha256).toBe(before.digest);
    await page.goto('about:blank');
    const { dialog, digest } = await open('revised');
    const input = dialog.getByLabel('Compare earlier snapshot');
    await input.setInputFiles({ name: 'foreign.json', mimeType: 'application/json',
      buffer: Buffer.from(JSON.stringify({ ...prior, target: 'AB' })) });
    await expect(dialog.getByRole('alert')).toContainText('same layout');
    await input.setInputFiles(snapshot);
    const changes = dialog.getByRole('region', { name: 'Cell comparison' });
    await expect(changes.getByText('R3C3 · changed')).toBeVisible();
    await expect(changes.getByText('R4C4 · cleared')).toBeVisible();
    await expect(changes.getByText('R5C3 · filled')).toBeVisible();
    await expect(changes.getByText('Valve relocated')).toBeVisible();
    expect(await dialog.evaluate(e => e.scrollWidth <= e.clientWidth)).toBe(true);
    await changes.scrollIntoViewIfNeeded();
    await info.attach('Native table comparison', { body: await page.screenshot(), contentType: 'image/png' });
    const file = await download(page, dialog, 'Save cell comparison', 'native-comparison.json', info);
    const report = JSON.parse(await readFile(file, 'utf8'));
    expect(report.source_sha256).toBe(digest);
    expect(report.original_sha256).toBe(before.digest);
    expect(report.changes.map(c => c.action)).toEqual([
      'review', 'review', 'review', 'changed', 'cleared', 'filled', 'filled', 'filled', 'filled',
    ]);
    await input.setInputFiles({ name: 'broken.json', mimeType: 'application/json', buffer: Buffer.from('{}') });
    await expect(dialog.getByRole('alert')).toBeVisible();
    await expect(changes).toHaveCount(0);
    expect(errors).toEqual([]);
  });

for (const angle of [0, 90]) test(`find stale block text on a ${angle}° native revision table`,
  { tag: '@seeded-workstation' }, async ({ page }, info) => {
    await page.setViewportSize({ width: 360, height: 780 });
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    const source = path.join(path.dirname(sheet), 'native-issued.dxf');
    const issued = await readFile(source);
    // Rotate the block reference and the table axis together. Keep text in local coordinates.
    const original = issued.toString('utf8').replaceAll('\r\n', '\n');
    const placed = angle === 0 ? original : original
      .replace('100\nAcDbTable\n', ' 50\n90.0\n100\nAcDbTable\n')
      .replace('AcDbTable\n343\n31\n 11\n1.0\n 21\n0.0', 'AcDbTable\n343\n31\n 11\n0.0\n 21\n1.0');
    const stale = Buffer.from(placed.replace('Issued for review', 'Withdrawn'));
    expect(stale.toString('utf8').match(/Issued for review/g)).toHaveLength(2);
    const file = { name: 'stale.dxf', mimeType: 'application/octet-stream', buffer: stale };
    const { dialog } = await openTable(page, file);
    await dialog.getByLabel('Sheet and revision source').selectOption({ label: 'A-301 · Native table · 34' });
    const current = dialog.getByRole('region', { name: 'Current drawing' });
    await expect(current.getByText('Layer Revisions · locked')).toBeVisible();
    await expect(current.getByText(`Table rotation ${angle}°`)).toBeVisible();
    await expect(current.getByText('Block · 17 cells checked · 1 difference', { exact: true })).toBeVisible();
    await expect(current.getByText('R3C3')).toBeVisible();
    await expect(current.getByText(/Withdrawn.*3C/)).toBeVisible();
    await expect(dialog.getByRole('cell', { name: 'Issued for review' })).toBeVisible();
    await expect(dialog.getByRole('button', { name: 'Preview row' })).toHaveCount(0);
    expect(await dialog.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
    await current.scrollIntoViewIfNeeded();
    await info.attach('Stale label on A-301', { body: await page.screenshot(), contentType: 'image/png' });
    await info.attach('stale.dxf', { body: stale, contentType: 'application/octet-stream' });
    const snapshot = await download(page, dialog, 'Save table snapshot', 'stale.json', info);
    const saved = JSON.parse(await readFile(snapshot, 'utf8'));
    expect(saved.source_sha256).toBe(createHash('sha256').update(stale).digest('hex'));
    expect(saved.graphics.block.mismatches).toEqual([{
      row: 3, column: 3, expected: 'Issued for review', found: ['Withdrawn'], sources: ['3C'],
    }]);
    await page.goto('about:blank');
    const next = (await openTable(page, source)).dialog;
    await next.getByLabel('Sheet and revision source').selectOption({ label: 'A-301 · Native table · 34' });
    const earlier = next.getByLabel('Compare earlier snapshot');
    await earlier.setInputFiles(snapshot);
    const comparison = next.getByRole('region', { name: 'Cell comparison' });
    await expect(comparison.getByText(/Withdrawn.*3C/)).toBeVisible();
    const report = await download(page, next, 'Save cell comparison', 'reconciled.json', info);
    const diff = JSON.parse(await readFile(report, 'utf8'));
    expect(diff.version).toBe(6);
    expect(diff.original_graphics).toEqual(saved.graphics);
    expect(diff.original_graphics.rotation_degrees).toBe(angle);
    expect(diff.graphics.rotation_degrees).toBe(0);
    expect(diff.graphics.block.mismatches).toEqual([]);
    expect(diff.changes.map(change => change.action)).toEqual(['review', 'review', 'review']);
    await earlier.setInputFiles(path.join(path.dirname(sheet), 'native-v1.json'));
    await expect(comparison.getByText(/Version 1 compares embedded values only/)).toBeVisible();
    await expect(comparison.getByText(/Withdrawn/)).toHaveCount(0);
    expect(errors).toEqual([]);
  });

test('separate a verified uppercase display from conflicts and empty numeric cells',
  { tag: '@seeded-workstation' }, async ({ page }, info) => {
    await page.setViewportSize({ width: 360, height: 780 });
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    const fixture = name => path.join(path.dirname(sheet), name);
    const { dialog } = await openTable(page, fixture('native-format.dxf'));
    await dialog.getByLabel('Sheet and revision source').selectOption({ label: 'A-301 · Native table · 34' });
    const grid = dialog.getByRole('region', { name: 'Embedded cell values' });
    const cell = (row, col) => grid.getByRole('row', { name: new RegExp('^R' + row + ' ') })
      .getByRole('cell').nth(col - 1);
    await expect(cell(3, 3)).toContainText('formatted · ISSUED FOR REVIEW');
    await expect(cell(3, 3)).toContainText('Stored "Issued for review"');
    await expect(cell(3, 3)).toContainText('Format %tc1');
    await expect(cell(4, 3)).toContainText('conflict · WITHDRAWN');
    await expect(cell(5, 1)).toContainText('Stored "0"');
    await expect(cell(5, 2)).toContainText('Empty flag set');
    await expect(cell(5, 3)).toContainText('unsupported · VERIFY');
    await expect(cell(5, 4)).toContainText('Stored "%<Ref>%"');
    await expect(dialog.getByRole('button', { name: 'Preview row' })).toHaveCount(0);
    await cell(3, 3).scrollIntoViewIfNeeded();
    await info.attach('Native value and format', { body: await page.screenshot(), contentType: 'image/png' });
    const snapshot = await download(page, dialog, 'Save table snapshot', 'format.json', info);
    const saved = JSON.parse(await readFile(snapshot, 'utf8'));
    expect(saved.version).toBe(6);
    expect(saved.rows[2][2].record.raw).toBe('Issued for review');
    expect(saved.rows[4][0].record.empty).toBe(false);
    expect(saved.rows[4][1].record.empty).toBe(true);
    const earlier = dialog.getByLabel('Compare earlier snapshot');
    await earlier.setInputFiles(fixture('native-v2.json'));
    const comparison = dialog.getByRole('region', { name: 'Cell comparison' });
    await expect(comparison.getByText(/Version 2 predates/)).toBeVisible();
    const legacy = await download(page, dialog, 'Save cell comparison', 'comparison-v2.json', info);
    expect(JSON.parse(await readFile(legacy, 'utf8'))).toEqual(
      JSON.parse(await readFile(fixture('native-comparison-v2.json'), 'utf8')));
    await earlier.setInputFiles(snapshot);
    await expect(comparison.getByText(/Version 2 predates/)).toHaveCount(0);
    await expect(comparison.getByText('R3C3 · review')).toBeVisible();
    expect(errors).toEqual([]);
  });

test('find stale linked cells behind an unchanged native table on a narrow sheet',
  { tag: '@seeded-workstation' }, async ({ page }, info) => {
    const errors = [];
    page.on('pageerror', err => errors.push(err.message));
    await page.setViewportSize({ width: 360, height: 820 });
    const fixture = name => path.join(path.dirname(sheet), name);
    const { dialog } = await openTable(page, fixture('native-linked.dxf'));
    await dialog.getByLabel('Sheet and revision source').selectOption({ label: 'A-301 · Native table · 34' });
    const current = dialog.getByRole('region', { name: 'Current drawing' });
    await expect(current.getByText('Block · 17 cells checked · 0 differences')).toBeVisible();
    await expect(current.getByText('Linked content 4F · 17 cells checked · 3 differences')).toBeVisible();
    await expect(current.getByText(/Withdrawn.*stored/)).toBeVisible();
    await expect(current.getByText(/Prior route.*displayed/)).toBeVisible();
    await expect(current.getByText('R5C1')).toBeVisible();
    await expect(dialog.getByRole('button', { name: 'Preview row' })).toHaveCount(0);
    expect(await dialog.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
    await current.scrollIntoViewIfNeeded();
    await info.attach('Linked text on A-301', { body: await page.screenshot(), contentType: 'image/png' });
    const snapshot = await download(page, dialog, 'Save table snapshot', 'linked.json', info);
    const saved = JSON.parse(await readFile(snapshot, 'utf8'));
    expect(saved.graphics.linked.mismatches.map(m => [m.row, m.column])).toEqual([[3, 3], [4, 3], [5, 1]]);
    await page.goto('about:blank');
    const next = (await openTable(page, fixture('native-issued.dxf'))).dialog;
    await next.getByLabel('Sheet and revision source').selectOption({ label: 'A-301 · Native table · 34' });
    const earlier = next.getByLabel('Compare earlier snapshot');
    await earlier.setInputFiles(snapshot);
    const comparison = next.getByRole('region', { name: 'Cell comparison' });
    await expect(comparison.getByText(/Withdrawn.*stored/)).toBeVisible();
    const report = await download(page, next, 'Save cell comparison', 'linked-comparison.json', info);
    const diff = JSON.parse(await readFile(report, 'utf8'));
    expect(diff.original_graphics.linked).toEqual(saved.graphics.linked);
    expect(diff.graphics.linked).toBeUndefined();
    expect(diff.changes.every(change => change.action === 'review')).toBe(true);
    await earlier.setInputFiles(fixture('native-linked-v3.json'));
    await expect(comparison.getByText(/Save a new snapshot to compare linked content/)).toBeVisible();
    await expect(comparison.getByText(/Withdrawn/)).toHaveCount(0);
    expect(errors).toEqual([]);
  });


test('approve four new labels in an empty frame and continue from the issued drawing',
  { tag: '@seeded-workstation' }, async ({ page }, info) => {
    await page.setViewportSize({ width: 360, height: 810 });
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    const source = path.join(path.dirname(sheet), 'frame.dxf');
    const { dialog, session_id } = await openTable(page, source);
    const label = 'Model · Revision frame · 34';
    await dialog.getByLabel('Sheet and revision source').selectOption({ label });
    await expect(dialog.getByText(/3 rows in issue order/)).toBeVisible();
    await expect(dialog.getByText('Empty', { exact: true })).toHaveCount(3);
    await entry(dialog, 'A');
    const preview = dialog.getByRole('region', { name: 'Row preview' });
    await expect(preview.getByText('New text on Revisions')).toBeVisible();
    await expect(preview.getByText('Description · (76.5, 73) mm')).toBeVisible();
    await preview.scrollIntoViewIfNeeded();
    await info.attach('Four new positions', { body: await page.screenshot(), contentType: 'image/png' });
    const file = await download(page, dialog, 'Save preview', 'frame-preview.json', info);
    const report = JSON.parse(await readFile(file, 'utf8'));
    expect(report.destination).toBe(1);
    const member = await approve(page, dialog, report, file, info);
    expect(member('source.dxf').equals(await readFile(source))).toBe(true);
    const active = await page.request.get('/api/dxf', { params: { session_id, type: 'original' } });
    expect((await active.body()).equals(await readFile(source))).toBe(true);
    const issued = new DxfParser().parseSync(member('issue/issued.dxf').toString());
    const cells = issued.entities.filter(e => e.type === 'TEXT' && e.layer === 'Revisions');
    expect(cells).toHaveLength(8);
    await page.goto('about:blank');
    const next = (await openTable(page, info.outputPath('issued.dxf'))).dialog;
    await next.getByLabel('Sheet and revision source').selectOption({ label });
    await expect(next.getByText('A · 2026-12-25 · Coordination update · JD')).toBeVisible();
    await entry(next, 'A');
    await expect(next.getByText(/Duplicate revision A/)).toBeVisible();
    await entry(next, 'B');
    await expect(next.getByText('Model · Row 2', { exact: true })).toBeVisible();
    expect(errors).toEqual([]);
  });

test('a stale native revision table stops DWG delivery and preserves the approved DXF',
  { tag: '@seeded-workstation' }, async ({ page }, info) => {
    const source = path.join(path.dirname(sheet), 'native-linked.dxf');
    await page.goto('/');
    const upload = page.waitForResponse(r => r.url().endsWith('/api/upload'));
    await page.getByTestId('file-upload-input').setInputFiles(source);
    const { session_id } = await (await upload).json();
    await page.getByTestId('chat-textarea').fill('move 30 by (2,3)');
    await page.getByTestId('chat-send').click();
    await page.getByRole('button', { name: 'Review Selected' }).click();
    await page.getByRole('button', { name: 'Approve & Apply' }).click();
    const first = await download(page, page, 'Download Edited DXF', 'before.dxf', info);
    const rejected = page.waitForResponse(r => new URL(r.url()).searchParams.get('format') === 'dwg');
    await page.getByRole('button', { name: 'Download Edited DWG' }).click();
    expect((await rejected).status()).toBe(422);
    await expect(page.getByText(/R3C3.*Download the edited DXF/)).toBeVisible();
    await info.attach('DWG refusal', { body: await page.screenshot(), contentType: 'image/png' });
    const second = await download(page, page, 'Download Edited DXF', 'after.dxf', info);
    const bytes = await readFile(second);
    expect(bytes.equals(await readFile(first))).toBe(true);
    const doc = new DxfParser().parseSync(bytes.toString());
    const line = doc.entities.find(entity => entity.handle === '30');
    expect(line.vertices.map(({ x, y }) => [x, y])).toEqual([[2, 3], [142, 3]]);
    const original = await page.request.get('/api/dxf', { params: { session_id, type: 'original' } });
    expect((await original.body()).equals(await readFile(source))).toBe(true);
  });

test('a nonprinting revision field blocks only its sheet', { tag: '@seeded-workstation' }, async ({ page }, info) => {
  const original = (await readFile(sheet, 'utf8')).replaceAll('\r\n', '\n');
  const field = 'ATTRIB\n  5\n50\n330\n1B\n100\nAcDbEntity\n 67\n1\n  8\n';
  const buffer = Buffer.from(original.replace(field + '0\n', field + 'Defpoints\n'));
  const { dialog, session_id } = await openTable(page, {
    name: 'nonprinting.dxf', mimeType: 'application/octet-stream', buffer,
  });
  const source = dialog.getByLabel('Sheet and revision source');
  await source.selectOption({ label: 'A-101 · ISSUE_BOX · 4D' });
  await entry(dialog, 'C');
  await expect(dialog.getByRole('alert')).toContainText('Layer Defpoints does not plot (ATTRIB 50)');
  await expect(dialog.getByRole('button', { name: 'Approve and issue copy' })).toHaveCount(0);
  await info.attach('Nonprinting field', { body: await page.screenshot(), contentType: 'image/png' });
  const response = await page.request.get('/api/dxf', { params: { session_id, type: 'original' } });
  expect((await response.body()).equals(buffer)).toBe(true);
  await source.selectOption({ label: 'A-102 · ISSUE_BOX · 5C' });
  await entry(dialog, 'C');
  await expect(dialog.getByRole('status')).toHaveText('A-102 · Row 3');
});

test('native text can match even when the label will not plot', { tag: '@seeded-workstation' }, async ({ page }, info) => {
  const original = (await readFile(path.join(path.dirname(sheet), 'native-issued.dxf'), 'utf8')).replaceAll('\r\n', '\n');
  const label = 'MTEXT\n  5\n3C\n330\n31\n100\nAcDbEntity\n  8\n';
  const buffer = Buffer.from(original.replace(label + '0\n', label + 'Defpoints\n'));
  const { dialog } = await openTable(page, {
    name: 'nonprinting-table.dxf', mimeType: 'application/octet-stream', buffer,
  });
  await dialog.getByLabel('Sheet and revision source').selectOption({ label: 'A-301 · Native table · 34' });
  const current = dialog.getByRole('region', { name: 'Current drawing' });
  await expect(current.getByRole('alert')).toContainText('Layer Defpoints does not plot (MTEXT 3C)');
  await expect(current.getByText('Block · 17 cells checked · 0 differences')).toBeVisible();
  await info.attach('Source DXF', { body: buffer, contentType: 'application/octet-stream' });
  await info.attach('Plot warning', { body: await page.screenshot(), contentType: 'image/png' });
  await dialog.getByRole('button', { name: 'Close' }).click();
  await page.getByTestId('chat-textarea').fill('move 30 by (2,3)');
  await page.getByTestId('chat-send').click();
  await page.getByRole('button', { name: 'Review Selected' }).click();
  await page.getByRole('button', { name: 'Approve & Apply' }).click();
  const rejected = page.waitForResponse(r => new URL(r.url()).searchParams.get('format') === 'dwg');
  await page.getByRole('button', { name: 'Download Edited DWG' }).click();
  expect((await rejected).status()).toBe(422);
  await expect(page.getByText(/Defpoints does not plot.*Download the edited DXF/)).toBeVisible();
  const dxf = await download(page, page, 'Download Edited DXF', 'edited.dxf', info);
  const line = new DxfParser().parseSync(await readFile(dxf, 'utf8')).entities.find(e => e.handle === '30');
  expect(line.vertices.map(({ x, y }) => [x, y])).toEqual([[2, 3], [142, 3]]);
});

test('reopen a native row plan and verify a returned DXF on a narrow screen',
  { tag: '@seeded-workstation' }, async ({ page }, info) => {
    test.setTimeout(180_000);
    const source = path.join(path.dirname(sheet), 'native-before.dxf');
    const returned = path.join(path.dirname(sheet), 'native-return.dxf');
    const digest = bytes => createHash('sha256').update(bytes).digest('hex');
    const errors = [];
    page.on('pageerror', e => errors.push(e.message));
    const open = async () => {
      const opened = await openTable(page, source);
      await opened.dialog.getByLabel('Sheet and revision source').selectOption({ label: 'A-301 · Native table · 34' });
      await opened.dialog.getByText('Plan or check a revision row').click();
      return opened;
    };
    const library = async () => {
      const response = await page.request.get('/api/documents');
      expect(response.ok()).toBe(true);
      return (await response.json()).documents.map(doc => doc.doc_id).sort();
    };
    const documents = await library();
    const first = await open();
    for (const [field, value] of Object.entries({
      Revision: 'C', 'Issue date': '2026-12-26', Description: 'Valve relocated', Initials: 'TH',
    })) await first.dialog.getByLabel(field, { exact: true }).fill(value);
    await first.dialog.getByRole('button', { name: 'Plan next row' }).click();
    const cells = first.dialog.getByRole('listitem');
    await expect(cells.filter({ hasText: 'R5C2 · BY' })).toContainText('TH', { timeout: 30000 });
    await expect(cells.filter({ hasText: 'R5C3 · DATE' })).toContainText('2026-12-26');
    const plan = await download(page, first.dialog, 'Save row plan', 'native-plan.json', info);
    const raw = await readFile(plan);
    const approved = digest(raw);
    await expect(first.dialog.getByText(approved)).toBeVisible();
    await first.dialog.getByText('Row 5 · A-301 · Table 34').scrollIntoViewIfNeeded();
    await info.attach('Planned cells', { body: await page.screenshot(), contentType: 'image/png' });

    await page.goto('about:blank');
    await page.setViewportSize({ width: 360, height: 780 });
    const { dialog, session_id } = await open();
    expect(session_id).not.toBe(first.session_id);
    // A file picker can supply arbitrary MIME metadata. Only newly created JSON is downloadable.
    await dialog.getByLabel('Reopen a saved row plan').setInputFiles({
      name: 'saved-plan.json', mimeType: 'text/html', buffer: raw,
    });
    const approval = dialog.getByLabel('Recorded plan SHA-256');
    await expect(approval).toBeVisible({ timeout: 30000 });
    await expect(dialog.getByRole('button', { name: 'Save row plan' })).toHaveCount(0);
    await approval.fill('0'.repeat(64));
    const run = dialog.getByRole('button', { name: 'Check returned row' });
    await expect(dialog.getByRole('alert')).toContainText('differs from the approved plan');
    await expect(run).toBeDisabled();
    await approval.fill(approved);
    const file = dialog.getByLabel('Returned DXF', { exact: true });
    const bytes = await readFile(returned);
    await file.setInputFiles({ name: 'wrong.dxf', mimeType: 'application/octet-stream',
      buffer: Buffer.from(bytes.toString().replaceAll('Valve relocated', 'Wrong entry')) });
    await dialog.getByRole('checkbox', { name: /I reviewed/ }).check();
    await run.click();
    await expect(dialog.getByRole('alert')).toContainText('R5C4', { timeout: 30000 });
    // Leave the typed cell and its visible text intact, move only the block label.
    const misplaced = bytes.toString().replace(/152\.0(?=\s+20\s+-45\.0\s+30\s+0\.0)/, '199.99');
    expect(misplaced).not.toBe(bytes.toString());
    await file.setInputFiles({ name: 'misplaced.dxf', mimeType: 'application/octet-stream',
      buffer: Buffer.from(misplaced) });
    await run.click();
    await expect(dialog.getByRole('alert')).toContainText('R5C4 against R4C4', { timeout: 30000 });
    await expect(dialog.getByRole('button', { name: 'Save row check' })).toHaveCount(0);
    await file.setInputFiles(returned);
    await run.click();
    const verified = dialog.getByRole('region', { name: 'Verified return' });
    await expect(verified.getByText(digest(bytes))).toBeVisible({ timeout: 30000 });
    await expect(dialog.getByRole('alert')).toHaveCount(0);
    expect(await dialog.evaluate(e => e.scrollWidth <= e.clientWidth)).toBe(true);
    await verified.scrollIntoViewIfNeeded();
    await info.attach('Verified row', { body: await page.screenshot(), contentType: 'image/png' });
    const receipt = await download(page, dialog, 'Save row check', 'native-check.json', info);
    const report = JSON.parse(await readFile(receipt, 'utf8'));
    expect(report.plan_sha256).toBe(approved);
    expect(report.plan.original.source_sha256).toBe(digest(await readFile(source)));
    expect(report.returned.rows[4].map(c => c.value)).toEqual(['C', 'TH', '2026-12-26', 'Valve relocated']);
    expect(report.returned.rows[5]).toEqual(report.plan.original.rows[5]);
    const saved = dialog.getByLabel('Saved check to verify');
    await saved.setInputFiles(receipt);
    await expect(verified).toHaveCount(0);
    await dialog.getByRole('button', { name: 'Verify saved check' }).click();
    await expect(verified.getByText(/Saved check verified/)).toBeVisible({ timeout: 30000 });
    await file.setInputFiles([]);
    await expect(verified).toHaveCount(0);
    const original = await page.request.get('/api/dxf', { params: { session_id, type: 'original' } });
    expect(original.ok()).toBe(true);
    expect((await original.body()).equals(await readFile(source))).toBe(true);
    const current = await page.request.post('/api/revision-table', { data: { session_id } });
    expect((await current.json()).source_sha256).toBe(report.plan.original.source_sha256);
    expect(await library()).toEqual(documents);
    expect(errors).toEqual([]);
  });
