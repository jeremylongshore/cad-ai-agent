import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import { test, expect } from '@playwright/test';

const sha = bytes => createHash('sha256').update(bytes).digest('hex');
const applyPath = '/api/revision/apply';

function plan(name, width) {
  const groups = [0, 'SECTION', 2, 'ENTITIES', 0, 'LINE', 5, '100', 8, '0',
    10, 0, 20, 0, 11, 18, 21, 0, 0, 'TEXT', 5, '101', 8, '0',
    10, 2, 20, 3, 40, 0.25, 41, width, 1, 'STA 10', 0, 'ENDSEC', 0, 'EOF', ''];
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
