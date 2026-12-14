import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import { test, expect } from '@playwright/test';

const sha = bytes => createHash('sha256').update(bytes).digest('hex');
const applyPath = '/api/revision/apply';

function plan(name, width, secondWidth) {
  const groups = [0, 'SECTION', 2, 'ENTITIES', 0, 'LINE', 5, '100', 8, '0',
    10, 0, 20, 0, 11, 18, 21, 0, 0, 'TEXT', 5, '101', 8, '0',
    10, 2, 20, 3, 40, 0.25, 41, width, 1, 'STA 10'];
  if (secondWidth !== undefined) groups.push(0, 'TEXT', 5, '102', 8, '0',
    10, 12, 20, 6, 40, 0.25, 41, secondWidth, 1, 'STA 20');
  groups.push(0, 'ENDSEC', 0, 'EOF', '');
  return { name, mimeType: 'application/dxf', buffer: Buffer.from(groups.join('\n')) };
}

test('recover the same native revision after the Apply response is lost', { tag: '@seeded-workstation' }, async ({ page }, info) => {
  const master = plan('issued.dxf', 1);
  const revision = plan('revised.dxf', 0.75);
  await page.goto('/');
  await page.getByTestId('file-upload-input').setInputFiles(master);
  await page.getByRole('tab', { name: 'Compare' }).click();
  const diff = page.waitForResponse(r => r.url().endsWith('/api/revision/diff'));
  await page.locator('input[type=file][accept=".dxf,.dwg"]').setInputFiles(revision);
  const review = await (await diff).json();
  expect(review.ops).toHaveLength(1);
  expect(review.ops[0].description).toContain('width factor');

  const apply = page.getByRole('button', { name: /Apply 1 Approved Change/i });
  const approve = page.getByRole('button', { name: /^Approve (All|eligible changes)$/i });
  if (await approve.isVisible()) await approve.click();
  if (!await apply.isVisible()) {
    await page.getByRole('button', { name: /Review.*Change/i }).first().click();
    if (await approve.isVisible()) await approve.click();
  }
  let first, firstKey, reviewed, originalZip;
  await page.route('**' + applyPath, async route => {
    firstKey = await route.request().headerValue('Idempotency-Key');
    reviewed = route.request().postDataJSON();
    const response = await route.fetch();
    expect(response.ok()).toBe(true);
    first = await response.json();
    const archive = await page.request.get('/api/revision/download', {
      headers: { Authorization: await route.request().headerValue('Authorization') },
      params: { session_id: reviewed.session_id, run_id: first.run_id },
    });
    expect(archive.ok()).toBe(true);
    originalZip = await archive.body();
    expect(first.bundle_sha256).toBe(sha(originalZip));
    expect(first.review_token).toBe(reviewed.review_token);
    await route.abort('connectionreset');
  }, { times: 1 });
  await apply.click();
  await expect(page.getByText(/Apply response unavailable/).first()).toBeVisible();
  const replay = page.waitForResponse(r => r.url().endsWith(applyPath));
  await apply.click();
  const response = await replay;
  expect(firstKey).toBeTruthy();
  expect(reviewed.review_token).toBeTruthy();
  expect(await response.request().headerValue('Idempotency-Key')).toBe(firstKey);
  expect(response.request().postDataJSON()).toEqual(reviewed);
  expect(await response.json()).toEqual(first);
  await expect(page.locator('.bundle-download__status')).toContainText(first.run_id);
  const downloading = page.waitForEvent('download');
  await page.getByRole('button', { name: /Download Bundle/ }).click();
  const download = await downloading;
  expect(download.suggestedFilename()).toBe('revision-' + first.run_id + '.zip');
  const packet = info.outputPath('recovered-revision.zip');
  await download.saveAs(packet);
  expect((await readFile(packet)).equals(originalZip)).toBe(true);
  const metadata = JSON.parse(execFileSync('unzip', ['-p', packet, 'run_metadata.json']));
  expect([metadata.master_hash, metadata.revision_hash]).toEqual([sha(master.buffer), sha(revision.buffer)]);
  const native = execFileSync('unzip', ['-p', packet, metadata.output_drawing.filename]);
  expect(sha(native)).toBe(metadata.output_drawing.sha256);
  expect(metadata.text_width_verification.checks[0]).toMatchObject({
    handle: '101', actual: { width_factor: 0.75 }, expected: { width_factor: 0.75 },
  });
  // Inspect the issued TEXT's own DXF group 41 independently of its verification receipt.
  const lines = native.toString().replaceAll('\r', '').trimEnd().split('\n');
  const entities = [];
  let current;
  for (let i = 0; i + 1 < lines.length; i += 2) {
    const code = Number(lines[i]), value = lines[i + 1];
    if (code === 0) {
      current = { type: value };
      entities.push(current);
    } else if (current) current[code] = value;
  }
  expect(entities.find(e => e.type === 'TEXT' && e[5] === '101')).toMatchObject({
    1: 'STA 10', 10: '2.0', 20: '3.0', 41: '0.75',
  });
  expect(entities.find(e => e.type === 'LINE' && e[5] === '100')).toMatchObject({
    10: '0.0', 20: '0.0', 11: '18.0', 21: '0.0',
  });
  await info.attach('recovered-native.dxf', { body: native, contentType: 'application/dxf' });
  await info.attach('retry-receipt.json', {
    body: JSON.stringify({ receipt: first, archive_sha256: sha(originalZip), drawing_sha256: sha(native) }),
    contentType: 'application/json',
  });

  await page.getByRole('button', { name: 'Review decisions' }).click();
  const next = page.waitForResponse(r => r.url().endsWith(applyPath));
  await apply.click();
  const deliberate = await next;
  expect(await deliberate.request().headerValue('Idempotency-Key')).not.toBe(firstKey);
  expect((await deliberate.json()).run_id).not.toBe(first.run_id);
});

test('recover a lost bulk decision and deliver only the latest reviewed widths', { tag: '@seeded-workstation' }, async ({ page }, info) => {
  const master = plan('issued.dxf', 1, 1);
  const revision = plan('revision.dxf', 0.75, 0.8);
  await page.goto('/');
  await page.getByTestId('file-upload-input').setInputFiles(master);
  await page.getByRole('tab', { name: 'Compare' }).click();
  const diff = page.waitForResponse(r => r.url().endsWith('/api/revision/diff'));
  await page.locator('input[type=file][accept=".dxf,.dwg"]').setInputFiles(revision);
  const comparison = await (await diff).json();
  expect(comparison.ops).toHaveLength(2);
  const approve = page.getByRole('button', { name: 'Approve All', exact: true });
  await expect(approve).toBeVisible();

  const path = '/api/revision/approve';
  let first, submitted;
  await page.route('**' + path, async route => {
    submitted = route.request().postDataJSON();
    const response = await route.fetch();
    expect(response.status()).toBe(200);
    first = await response.json();
    await route.abort('failed');
  }, { times: 1 });
  await approve.click();
  await expect(page.getByText(/Decision response unavailable/)).toBeVisible();
  expect(submitted.review_token).toBe(comparison.review_token);
  expect(submitted.approvals).toHaveLength(2);
  const sid = { session_id: submitted.session_id };
  const headers = { Authorization: 'Bearer dev-token' };
  const publish = await page.request.post(applyPath, { headers, data: { ...sid, review_token: first.review_token } });
  expect(publish.ok()).toBe(true);
  const published = await publish.json();
  const download = async runId => {
    const response = await page.request.get('/api/revision/download', { headers, params: { ...sid, run_id: runId } });
    expect(response.ok()).toBe(true);
    return response.body();
  };
  const original = await download(published.run_id);
  const retry = page.waitForResponse(r => r.url().endsWith(path));
  await approve.click();
  const replay = await retry;
  expect(replay.request().postDataJSON()).toEqual(submitted);
  expect(await replay.json()).toEqual(first);
  expect((await download(published.run_id)).equals(original)).toBe(true);

  const op = comparison.ops.find(o => o.target_handle === '101');
  const newest = await page.request.post(path, { headers, data: { ...sid,
    review_token: first.review_token, approvals: [{ op_id: op.op_id, action: 'reject' }],
  } });
  expect(newest.ok()).toBe(true);
  const current = await newest.json();
  const conflict = page.waitForResponse(r => r.url().endsWith(path));
  await page.getByTestId('revision-op-item').filter({ has: page.getByRole('button', { name: 'Approved', exact: true }) }).first()
    .getByRole('button', { name: 'Approved', exact: true }).click();
  expect((await conflict).status()).toBe(409);
  await expect(page.getByText(/Current decisions are shown/)).toBeVisible();
  await expect(page.getByText('1 rejected', { exact: true })).toBeVisible();
  const receipt = page.waitForResponse(r => r.url().endsWith(applyPath));
  await page.getByRole('button', { name: 'Apply 1 Approved Change' }).click();
  const applied = await receipt;
  expect(applied.request().postDataJSON().review_token).toBe(current.review_token);
  const run = await applied.json();
  const downloading = page.waitForEvent('download');
  await page.getByRole('button', { name: /Download Bundle/ }).click();
  const packet = info.outputPath('reviewed-decision.zip');
  await (await downloading).saveAs(packet);
  expect(sha(await readFile(packet))).toBe(run.bundle_sha256);
  const metadata = JSON.parse(execFileSync('unzip', ['-p', packet, 'run_metadata.json']));
  expect([metadata.master_hash, metadata.revision_hash]).toEqual([sha(master.buffer), sha(revision.buffer)]);
  const decisions = metadata.review.approval_set.decisions;
  expect(decisions.find(d => d.op_id === op.op_id)).toMatchObject({ status: 'rejected', reviewer: { source: 'browser_session' } });
  const native = execFileSync('unzip', ['-p', packet, metadata.output_drawing.filename]);
  expect(sha(native)).toBe(metadata.output_drawing.sha256);
  const pairs = native.toString().trimEnd().split(/\r?\n/);
  const widths = new Map();
  let type, handle;
  for (let i = 0; i < pairs.length; i += 2) {
    const code = Number(pairs[i]), value = pairs[i + 1];
    if (code === 0) { type = value; handle = null; }
    if (type !== 'TEXT') continue;
    if (code === 5) { handle = value; widths.set(handle, 1); }
    if (code === 41) widths.set(handle, Number(value));
  }
  expect(Object.fromEntries(widths)).toEqual({ '101': 1, '102': 0.8 });
  await info.attach('decision-recovery.json', { body: JSON.stringify({ submitted, first, current, run, decisions }), contentType: 'application/json' });
  await info.attach('latest-reviewed.dxf', { body: native, contentType: 'application/dxf' });

  await page.getByRole('button', { name: 'Review decisions' }).click();
  const replacement = await page.request.post('/api/revision/diff', { headers, data: sid });
  expect(replacement.ok()).toBe(true);
  await page.getByRole('button', { name: 'Reject All', exact: true }).click();
  await expect(page.getByText(/The comparison was replaced/)).toBeVisible();
  await expect(page.getByTestId('revision-op-item')).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Upload Revision (.dxf / .dwg)' })).toBeVisible();
  const reloaded = page.waitForResponse(r => r.url().endsWith('/api/revision/diff'));
  await page.locator('input[type=file][accept=".dxf,.dwg"]').setInputFiles(revision);
  expect((await reloaded).ok()).toBe(true);
  await expect(page.getByTestId('revision-op-item')).toHaveCount(2);
});
