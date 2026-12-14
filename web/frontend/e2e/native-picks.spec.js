import { createHash } from 'node:crypto';
import { readFile, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { test, expect } from '@playwright/test';

// Symmetric extents keep the first LINE's native anchor at the fitted canvas center.
function drawing(name, x, y, label, extraGroups = []) {
  const strokes = [[0, 0, 1, 1], [-100, 0, 100, 0], [0, -100, 0, 100], [-85, -20, -70, -60],
    [80, -40, 65, -45], [60, 35, 82, 60], [-15, 40, -20, 75]];
  const groups = [0, 'SECTION', 2, 'ENTITIES'];
  strokes.forEach(([ax, ay, bx, by], index) => {
    groups.push(0, 'LINE', 5, (256 + index).toString(16), 8, '0',
      10, x + ax, 20, y + ay, 11, x + bx, 21, y + by);
  });
  if (label) groups.push(0, 'TEXT', 5, '200', 8, '0', 10, x, 20, y, 40, 2.5, 1, label);
  groups.push(...extraGroups, 0, 'ENDSEC', 0, 'EOF', '');
  return { name, mimeType: 'application/dxf', buffer: Buffer.from(groups.join('\n')) };
}

// Calibrate against two observed canvas clicks so this works at any viewport or device scale.
async function pickWorldPoint(page, canvas, x, y) {
  const click = async (position) => {
    const pending = page.waitForResponse((r) => r.url().endsWith('/api/entities/near'));
    await canvas.click({ position });
    const response = await pending;
    return { query: response.request().postDataJSON(), hits: (await response.json()).entities };
  };
  const box = await canvas.boundingBox();
  const first = { x: Math.floor(box.width / 3), y: Math.floor(box.height / 3) };
  const step = 40;
  const a = (await click(first)).query;
  const b = (await click({ x: first.x + step, y: first.y + step })).query;
  return click({
    x: first.x + (step * (x - a.x)) / (b.x - a.x),
    y: first.y + (step * (y - a.y)) / (b.y - a.y),
  });
}

test('viewer clicks preserve survey coordinates and zoom scales the pick radius', async ({ page }) => {
  const x = 701234.5678, y = 4498765.4321;
  await page.goto('/');
  await page.getByTestId('file-upload-input').setInputFiles(drawing('survey.dxf', x, y));
  const viewer = page.getByTestId('dxf-viewer');
  const canvas = viewer.locator('canvas');
  await expect(viewer.locator('.dxf-viewer__overlay')).toHaveCount(0);
  await expect(canvas).toHaveCount(1);
  async function pick() {
    const response = page.waitForResponse(res => res.url().includes('/api/entities/near'));
    await canvas.click();
    const result = await response;
    const search = result.request().postDataJSON();
    expect((await result.json()).entities.map(entity => entity.handle)).toContain('100');
    // Playwright rounds the clicked pixel on odd canvas sizes.
    expect(Math.abs(search.x - x)).toBeLessThan(search.radius / 4);
    expect(Math.abs(search.y - y)).toBeLessThan(search.radius / 4);
    return search.radius;
  }
  const originalRadius = await pick();
  await viewer.getByRole('button', { name: 'Zoom in' }).click();
  await expect.poll(pick).toBeCloseTo(originalRadius / 1.3, 3);
});

test('alignment uses the two native source drawings for manual control points', async ({ page }) => {
  const x = 701234.5678, y = 4498765.4321, rx = x + 24.75, ry = y - 64.25;
  await page.goto('/');
  await page.getByTestId('file-upload-input').setInputFiles(drawing('survey.dxf', x, y));
  await page.getByRole('tab', { name: 'Compare' }).click();
  await page.locator('input[type=file][accept=".dxf,.dwg"]').setInputFiles(drawing('revision.dxf', rx, ry));
  const source = page.waitForResponse(res => res.url().includes('type=revision'));
  await page.getByRole('button', { name: 'Refine' }).click();
  expect((await source).ok()).toBeTruthy();

  const panes = page.locator('.compare-split__pane');
  const master = panes.nth(0), revision = panes.nth(1);
  await expect(revision.locator('.compare-split__label')).toHaveText('Revision');
  await expect(panes.locator('.dxf-viewer__overlay')).toHaveCount(0);
  await master.locator('canvas').click();
  await expect(revision.locator('.compare-split__label')).toContainText('click corresponding point');
  const canvasRect = await master.locator('canvas').boundingBox();
  const marker = await master.getByTitle('Point 1').boundingBox();
  expect(Math.abs(marker.x + marker.width / 2 - canvasRect.x - canvasRect.width / 2)).toBeLessThan(2);
  expect(Math.abs(marker.y + marker.height / 2 - canvasRect.y - canvasRect.height / 2)).toBeLessThan(2);
  await revision.locator('canvas').click();
  const aligned = page.waitForResponse(res => res.url().includes('/api/revision/align'));
  await page.getByRole('button', { name: 'Re-align' }).click();
  const result = await aligned;
  expect(result.ok()).toBeTruthy();
  const [pair] = result.request().postDataJSON().control_points;
  const values = pair.split(/[:,]/).map(Number);
  for (const [i, native] of [x, y, rx, ry].entries()) {
    expect(Math.abs(values[i] - native)).toBeLessThan(1);
  }
  expect(values.some(v => Number(v.toFixed(2)) !== v)).toBeTruthy();
});

test('align inch and millimetre source drawings with native picks', { tag: '@seeded-workstation' }, async ({ page }, info) => {
  const seeds = path.resolve(import.meta.dirname, '../../../tests/fixtures/revision/mixed_units_alignment');
  await page.goto('/');
  await page.getByTestId('file-upload-input').setInputFiles(path.join(seeds, 'issued-inches.dxf'));
  await page.getByRole('tab', { name: 'Compare' }).click();
  const response = endpoint => page.waitForResponse(r =>
    r.request().method() === 'POST' && r.url().endsWith('/api/revision/' + endpoint));
  const initialDiff = response('diff');
  await page.locator('input[type=file][accept=".dxf,.dwg"]').setInputFiles(path.join(seeds, 'revised-mm.dxf'));
  const baseline = await initialDiff;
  expect(baseline.status()).toBe(200);
  const session_id = baseline.request().postDataJSON().session_id;
  const headers = { Authorization: await baseline.request().headerValue('authorization') };
  const overlay = async () => {
    const file = await page.request.get('/api/dxf', { headers, params: { session_id, type: 'comparison' } });
    expect(file.status()).toBe(200);
    return createHash('sha256').update(await file.body()).digest('hex');
  };
  const priorOverlay = await overlay();
  await page.getByRole('button', { name: 'Refine' }).click();
  const panes = page.locator('.compare-split__pane');
  await expect(panes.locator('canvas')).toHaveCount(2);
  await expect(panes.locator('.dxf-viewer__overlay')).toHaveCount(0);
  await panes.nth(0).locator('canvas').click();
  await expect(panes.nth(1)).toContainText('click corresponding point');
  await panes.nth(1).locator('canvas').click();
  // Link a second original location to the same revision point.
  const originalCanvas = panes.nth(0).locator('canvas');
  const bounds = await originalCanvas.boundingBox();
  await originalCanvas.click({ position: { x: bounds.width / 2 + 38, y: bounds.height / 2 } });
  await panes.nth(1).locator('canvas').click();
  const rejection = response('align');
  await page.getByRole('button', { name: 'Re-align' }).click();
  const rejected = await rejection;
  expect(rejected.status()).toBe(400);
  const message = (await rejected.json()).detail;
  expect(message).toContain('Control pairs 1 and 2 reuse the same revision point');
  await expect(page.getByText(message, { exact: true }).first()).toBeVisible();
  expect(await overlay()).toBe(priorOverlay);
  await page.getByRole('button', { name: 'Undo last pair' }).click();
  await expect(page.locator('.compare-float-bar--instruction')).toContainText('1/4 pairs');
  const aligned = response('align'), diffed = response('diff');
  await page.getByRole('button', { name: 'Re-align' }).click();
  const preview = await aligned;
  expect(preview.status()).toBe(200);
  const picked = await preview.json();
  expect(picked.method).toBe('manual');
  expect(picked.translation[0]).toBeCloseTo(-2, 1);
  expect(picked.translation[1]).toBeCloseTo(0, 1);
  const diff = await (await diffed).json();
  expect(diff.summary.unchanged).toBe(3);
  expect(diff.total_changes).toBe(0);

  // Replay two exact surveyed endpoints against the same authenticated browser session.
  const exact = await page.request.post('/api/revision/align', { headers, data: {
    session_id, control_points: ['0,0:50.8,0', '10,0:304.8,0'],
  } });
  expect(exact.status()).toBe(200);
  const result = await exact.json();
  expect(result.translation[0]).toBeCloseTo(-2, 10);
  expect(result.diagnostics.rms_residual).toBeCloseTo(0, 10);
  const compared = await page.request.post('/api/revision/diff', { headers, data: { session_id } });
  expect(compared.status()).toBe(200);
  const verified = await compared.json();
  expect(verified.summary.unchanged).toBe(3);
  expect(verified.ops).toEqual([]);
  const evidence = info.outputPath('mixed-unit-alignment.json');
  await writeFile(evidence, JSON.stringify({ rejection: message, preserved_overlay_sha256: priorOverlay, picked, exact: result, summary: verified.summary }, null, 2));
  await info.attach('mixed-unit-alignment.json', { path: evidence, contentType: 'application/json' });
});

test('a wall can be picked along its length and overlapping handles can be chosen', async ({ page }) => {
  const x = 701234.5678, y = 4498765.4321;
  await page.goto('/');
  await page.getByTestId('file-upload-input').setInputFiles(drawing('walls.dxf', x, y));
  const viewer = page.getByTestId('dxf-viewer');
  const canvas = viewer.locator('canvas');
  await expect(canvas).toBeVisible();
  await expect(viewer.locator('.dxf-viewer__overlay')).toHaveCount(0);
  await canvas.click();
  const choices = page.getByRole('group', { name: 'Choose an overlapping entity' });
  await choices.getByRole('button', { name: /Model.*101$/ }).click();
  await expect(choices).toHaveCount(0);
  const rect = await canvas.boundingBox();
  const result = page.waitForResponse(res => res.url().includes('/api/entities/near'));
  await canvas.click({position:{x:rect.width / 2 + 80, y:rect.height / 2}});
  const hits = (await (await result).json()).entities;
  expect(hits.map(hit => hit.handle)).toEqual(['101']);
});


// Read the native LINE handle and XY group codes from the downloaded ASCII fixture.
function lineGeometry(text) {
  const rows = text.trimEnd().split(/\r?\n/);
  const lines = new Map();
  let line;
  for (let i = 0; i < rows.length; i += 2) {
    const code = Number(rows[i]), value = rows[i + 1].trim();
    if (code === 0) line = value === 'LINE' ? {} : null;
    if (!line) continue;
    if (code === 5) lines.set(value.toUpperCase(), line);
    if ([10, 20, 11, 21].includes(code)) line[code] = Number(value);
  }
  return lines;
}

test('retry and approval move only the picked wall in the downloaded native drawing', { tag: '@seeded-workstation' }, async ({ page }, testInfo) => {
  const source = drawing('walls.dxf', 701234.5678, 4498765.4321);
  const original = lineGeometry(source.buffer.toString());
  await page.goto('/');
  const uploaded = page.waitForResponse(res => res.url().endsWith('/api/upload'));
  await page.getByTestId('file-upload-input').setInputFiles(source);
  expect((await uploaded).ok()).toBeTruthy();
  const viewer = page.getByTestId('dxf-viewer');
  const canvas = viewer.locator('canvas');
  await expect(canvas).toBeVisible();
  await expect(viewer.locator('.dxf-viewer__overlay')).toHaveCount(0);
  const rect = await canvas.boundingBox();
  await canvas.click({position:{x:rect.width / 2 + 80, y:rect.height / 2}});
  await expect(page.getByTestId('entity-tag-count')).toHaveText('1 selected');
  await page.getByTestId('chat-textarea').fill('Move selected by (10, 0)');
  await page.getByTestId('chat-send').click();
  await expect(page.getByRole('button', {name:'Review Selected'})).toBeVisible();
  const retry = page.waitForResponse(r => r.url().endsWith('/api/v2/prompt'));
  await page.getByRole('button', {name:'Retry this message'}).last().click();
  expect((await retry).request().postDataJSON().selected_regions).toEqual([{handles:['101']}]);
  await page.getByRole('button', {name:'Review Selected'}).click();
  await expect(page.getByText('Source selection 101')).toBeVisible();
  await page.getByRole('button', {name:'Info', exact:true}).click();
  const info = page.locator('.file-info');
  const count = info.locator('.file-info__stat').filter({hasText:'Entities'}).locator('.file-info__stat-value');
  const noteLayer = info.getByText('AI_REV_NOTES', {exact:true});
  await expect(count).toHaveText('7');
  let savedReceipt;
  let approvals = 0;
  page.on('request', request => {
    if (request.url().endsWith('/api/v2/approve')) approvals++;
  });
  await page.route('**/api/v2/apply', async route => {
    const response = await route.fetch();
    expect(response.ok()).toBeTruthy();
    savedReceipt = await response.json();
    await route.abort('connectionreset');
  }, {times: 1});
  await page.getByRole('button', {name:'Approve & Apply'}).click();
  const recovered = page.waitForResponse(res => res.url().endsWith('/api/v2/apply'));
  const preview = page.waitForResponse(res => {
    const url = new URL(res.url());
    return url.pathname === '/api/render' && url.searchParams.get('type') === 'edited';
  });
  await page.getByRole('button', {name:'Retry apply'}).click();
  expect(await (await recovered).json()).toEqual(savedReceipt);
  expect(approvals).toBe(1);
  const png = await preview;
  expect(png.ok()).toBe(true);
  const image = await png.body();
  await testInfo.attach('edited-survey.png', { body: image, contentType: 'image/png' });
  const ink = await page.evaluate(async data => {
    const bitmap = await createImageBitmap(await (await fetch(data)).blob());
    const context = new OffscreenCanvas(bitmap.width, bitmap.height).getContext('2d');
    context.drawImage(bitmap, 0, 0);
    const pixels = context.getImageData(0, 0, bitmap.width, bitmap.height).data;
    let count = 0;
    for (let i = 0; i < pixels.length; i += 4) {
      if (pixels[i + 3] > 127 && pixels[i] < 200) count++;
    }
    bitmap.close();
    return count;
  }, 'data:image/png;base64,' + image.toString('base64'));
  // The survey has seven visible lines. An origin-anchored note reduced it to four ink pixels.
  expect(ink).toBeGreaterThan(100);
  const dwgButton = page.getByRole('button', {name:'Download Edited DWG'});
  if (process.env.E2E_ODA_CONFIGURED === '1') {
    for (const attempt of [1, 2]) {
      const pending = page.waitForEvent('download');
      await dwgButton.click();
      const dwg = await pending;
      expect(dwg.suggestedFilename()).toBe('walls_edited.dwg');
      const result = testInfo.outputPath(`edited-${attempt}.dwg`);
      await dwg.saveAs(result);
      expect((await readFile(result)).length).toBeGreaterThan(0);
      await testInfo.attach(`edited-${attempt}.dwg`, {path:result, contentType:'application/octet-stream'});
    }
  } else {
    const unavailable = page.waitForResponse(res => new URL(res.url()).searchParams.get('format') === 'dwg');
    await dwgButton.click();
    expect((await unavailable).status()).toBe(422);
    await expect(page.getByText(/DWG export requires ODA File Converter on the server/)).toBeVisible();
  }
  const download = page.waitForEvent('download');
  await page.getByRole('button', {name:'Download Edited DXF'}).click();
  const path = testInfo.outputPath('approved.dxf');
  await (await download).saveAs(path);
  const bytes = await readFile(path);
  expect(createHash('sha256').update(bytes).digest('hex')).toBe(savedReceipt.data.output_sha256);
  const edited = lineGeometry(bytes.toString());
  expect([...edited.keys()].sort()).toEqual([...original.keys()].sort());
  for (const [handle, coords] of original) {
    const expected = {...coords};
    if (handle === '101') {
      expected[10] += 10;
      expected[11] += 10;
    }
    expect(edited.get(handle)).toEqual(expected);
  }
  await expect(count).toHaveText('8');
  await expect(noteLayer).toBeVisible();
  const undone = page.waitForResponse(res => res.url().endsWith('/api/undo'));
  await page.getByRole('button', {name:'Undo', exact:true}).click();
  expect((await undone).ok()).toBeTruthy();
  await expect(count).toHaveText('7');
  await expect(noteLayer).toHaveCount(0);
  const redone = page.waitForResponse(res => res.url().endsWith('/api/redo'));
  await page.getByRole('button', {name:'Redo', exact:true}).click();
  expect((await redone).ok()).toBeTruthy();
  await expect(count).toHaveText('8');
  await expect(noteLayer).toBeVisible();
});


test('quoted label commands and ordered handle edits survive review and DXF download', { tag: '@seeded-workstation' }, async ({ page }, info) => {
  const source = drawing('signed-walls.dxf', 20, 30, 'STORE');
  await page.goto('/');
  const upload = page.waitForResponse(res => res.url().endsWith('/api/upload'));
  await page.getByTestId('file-upload-input').setInputFiles(source);
  const uploaded = await upload;
  const { session_id } = await uploaded.json();
  const headers = { Authorization: await uploaded.request().headerValue('authorization') };
  const post = (route, body) => page.request.post(route, { headers, data: { session_id, ...body } });
  const literal = 'revision; delete entity 100';
  const prompt = `change text of 200 to "${literal}" then move 101 by (3, -2) and delete entity 106`;
  for (const route of ['/api/plan', '/api/v2/prompt']) {
    const planned = await (await post(route, { prompt })).json();
    expect(planned.operations.map(op => [op.op_type, op.target_handle])).toEqual([
      ['edit_text', '200'], ['move_entity', '101'], ['delete_entity', '106'],
    ]);
    expect(planned.operations[0].params.new_text).toBe(literal);
    const withheld = await (await post(route, { prompt: 'Do not delete entity 100.' })).json();
    expect(withheld.operations).toEqual([]);
    expect((await post('/api/apply', {})).status()).toBe(400);
    expect((await post('/api/v2/preview', {})).status()).toBe(400);
  }
  const scoped = await (await post('/api/v2/prompt', {
    prompt, selected_regions: [{ handles: ['101', '200'] }],
  })).json();
  expect(scoped.response_type).toBe('needs_clarification');
  expect(scoped.operations).toEqual([]);
  await page.getByTestId('chat-textarea').fill(prompt);
  await page.getByTestId('chat-send').click();
  await page.getByRole('button', { name: 'Review Selected' }).click();
  const applied = page.waitForResponse(res => res.url().endsWith('/api/v2/apply'));
  await page.getByRole('button', { name: 'Approve & Apply' }).click();
  const receipt = (await (await applied).json()).data;
  expect(receipt.status).toBe('success');
  const pending = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Download Edited DXF' }).click();
  const editedPath = info.outputPath('edited.dxf');
  await (await pending).saveAs(editedPath);
  const edited = await readFile(editedPath);
  expect(createHash('sha256').update(edited).digest('hex')).toBe(receipt.output_sha256);
  const lines = lineGeometry(edited.toString());
  const original = lineGeometry(source.buffer.toString());
  expect(lines.get('100')).toEqual(original.get('100'));
  expect(lines.get('101')).toEqual({ 10: -77, 20: 28, 11: 123, 21: 28 });
  expect(lines.has('106')).toBe(false);
  expect(edited.toString()).toMatch(/\r?\n\s*1\r?\nrevision; delete entity 100\r?\n/);
  const originalFile = await page.request.get('/api/dxf', {headers, params: { session_id, type: 'original' }});
  expect(await originalFile.body()).toEqual(source.buffer);
  await info.attach('issued.dxf', {body: source.buffer, contentType: 'application/dxf'});
  await info.attach('edited.dxf', {path: editedPath, contentType: 'application/dxf'});
  await info.attach('apply.json', {body: JSON.stringify(receipt), contentType: 'application/json'});
});


test('review shows cumulative native text and positions for the selected edits', { tag: '@seeded-workstation' }, async ({ page }, info) => {
  const source = drawing('sequence.dxf', 10, 20, 'STORE');
  await page.goto('/');
  const upload = page.waitForResponse(res => res.url().endsWith('/api/upload'));
  await page.getByTestId('file-upload-input').setInputFiles(source);
  const uploaded = await upload;
  const { session_id } = await uploaded.json();
  const headers = { Authorization: await uploaded.request().headerValue('authorization') };
  const prompt = 'move 200 by (3,2) then change text of 200 to "ARCHIVE" then move 200 by (5,-4) then change text of 200 to "RECORDS"';
  await page.getByTestId('chat-textarea').fill(prompt);
  await page.getByTestId('chat-send').click();
  const review = page.getByRole('button', { name: 'Review Selected' });
  await expect(review).toBeVisible();
  const previewSubset = () => page.request.post('/api/v2/preview', {
    headers, data: { session_id, selected_ops: [2,3] },
  });
  const subset = await (await previewSubset()).json();
  expect(subset.operations.map(op => op.before_state)).toEqual([{position:{x:10,y:20}}, {text:'STORE'}]);
  expect((await (await previewSubset()).json()).operations).toEqual(subset.operations);
  const pending = page.waitForResponse(res => res.url().endsWith('/api/v2/preview'));
  await review.click();
  const full = await (await pending).json();
  expect(full.data.plan_id).not.toBe(subset.data.plan_id);
  expect(full.operations[2].before_state.position).toEqual({x:13,y:22});
  expect(full.operations[2].after_state.position).toEqual({x:18,y:18});
  expect(full.operations[3].before_state.text).toBe('ARCHIVE');
  await expect(page.getByTestId('edit-op-item').nth(2)).toContainText('"x":18,"y":18');
  await expect(page.getByTestId('edit-op-item').nth(3)).toContainText('Before: {"text":"ARCHIVE"}');
  expect((await page.request.get('/api/download', {headers, params:{session_id}})).status()).toBe(404);
  const original = await page.request.get('/api/dxf', {headers, params:{session_id,type:'original'}});
  expect(await original.body()).toEqual(source.buffer);
  const applied = page.waitForResponse(res => res.url().endsWith('/api/v2/apply'));
  await page.getByRole('button', { name: 'Approve & Apply' }).click();
  const receipt = (await (await applied).json()).data;
  expect(receipt.preview_id).toBe(full.data.preview_id);
  const download = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Download Edited DXF' }).click();
  const dest = info.outputPath('ordered.dxf');
  await (await download).saveAs(dest);
  const output = await readFile(dest);
  expect(createHash('sha256').update(output).digest('hex')).toBe(receipt.output_sha256);
  const groups = output.toString().trimEnd().split(/\r?\n/);
  let label;
  for (let i=0; i<groups.length; i+=2) {
    const code = Number(groups[i]), value = groups[i+1].trim();
    if (code === 0) {
      if (label?.[5] === '200') break;
      label = value === 'TEXT' ? {} : null;
    }
    if (label) label[code] = value;
  }
  expect(label[1]).toBe(full.operations[3].after_state.text);
  expect({x:Number(label[10]), y:Number(label[20])}).toEqual(full.operations[2].after_state.position);
  await info.attach('ordered.dxf', {path:dest, contentType:'application/dxf'});
});

test(
  'exact planar transforms review and deliver the original and its displaced copy',
  { tag: '@seeded-workstation' },
  async ({ page }, info) => {
    const source = drawing('transform.dxf', 10, 20);
    await page.goto('/');
    const loaded = page.waitForResponse((r) => r.url().endsWith('/api/upload'));
    await page.getByTestId('file-upload-input').setInputFiles(source);
    const uploaded = await loaded;
    const { session_id } = await uploaded.json();
    const headers = { Authorization: await uploaded.request().headerValue('authorization') };
    const post = (route, body = {}) => page.request.post(route, { headers, data: { session_id, ...body } });
    const viewer = page.getByTestId('dxf-viewer');
    const canvas = viewer.locator('canvas');
    await expect(canvas).toBeVisible();
    await expect(viewer.locator('.dxf-viewer__overlay')).toHaveCount(0);
    const rect = await canvas.boundingBox();
    await canvas.click({ position: { x: rect.width / 2 + 80, y: rect.height / 2 } });
    await expect(page.getByTestId('entity-tag-count')).toHaveText('1 selected');
    const template = page.getByRole('combobox', { name: 'Use a transform template for the selection' });
    await template.selectOption({ label: 'Rotate' });
    await expect(page.getByTestId('chat-textarea')).toHaveValue('rotate selected by 90 degrees about (0, 0)');
    await page.getByTestId('chat-textarea').fill('rotate selected by 45 degrees about (10,20)');
    const picked = page.waitForResponse((r) => r.url().endsWith('/api/v2/prompt'));
    await page.getByTestId('chat-send').click();
    const pickResponse = await picked;
    expect(pickResponse.request().postDataJSON().selected_regions).toEqual([{ handles: ['101'] }]);
    expect((await pickResponse.json()).operations[0].params).toEqual({ angle: 45, cx: 10, cy: 20 });
    for (const first of ['copy selected by (5,-3)', 'mirror selected across x=8']) {
      const pick = await (
        await post('/api/v2/prompt', { prompt: first, selected_regions: [{ handles: ['100', '101'] }] })
      ).json();
      expect(pick.task_family).toBe('edit_plan');
      expect(pick.request_class).toBe('modify');
      expect(pick.audit.token_usage).toBeFalsy();
      expect(pick.operations.map((o) => o.target_handle)).toEqual(['100', '101']);
    }
    const prompt =
      'rotate 100 by 90 degrees about (10,20) then scale 100 by 2 about (11,20) then copy 100 by (5,-3) then mirror 100 across x=8 then mirror 100 across y=18';
    const legacy = await (await post('/api/plan', { prompt })).json();
    expect(legacy.operations.map((o) => o.op_type)).toEqual([
      'rotate_entity',
      'scale_entity',
      'copy_entity',
      'mirror_entity',
      'mirror_entity',
    ]);
    expect(legacy.operations[3].description).toContain('x=8');
    const bad = await (
      await post('/api/v2/prompt', { prompt: 'copy 100 by (5,0) then rotate 100 by 90 degrees' })
    ).json();
    expect(bad.response_type).toBe('needs_clarification');
    expect(bad.operations).toEqual([]);
    const planned = page.waitForResponse((r) => r.url().endsWith('/api/v2/prompt'));
    await page.getByTestId('chat-textarea').fill(prompt);
    await page.getByTestId('chat-send').click();
    expect((await (await planned).json()).audit.token_usage).toBeFalsy();
    const review = page.getByRole('button', { name: 'Review Selected' });
    await expect(review).toBeVisible();
    const subset = await (await post('/api/v2/preview', { selected_ops: [3] })).json();
    expect(subset.operations[0].after_state.position).toEqual({ x: 6, y: 20 });
    const ready = page.waitForResponse((r) => r.url().endsWith('/api/v2/preview'));
    await review.click();
    const full = await (await ready).json();
    expect(full.operations).toHaveLength(5);
    await expect(page.getByTestId('edit-op-item').nth(3)).toContainText('across x=8');
    await expect(page.getByTestId('edit-op-item').nth(4)).toContainText('across y=18');
    const applied = page.waitForResponse((r) => r.url().endsWith('/api/v2/apply'));
    await page.getByRole('button', { name: 'Approve & Apply' }).click();
    const receipt = await (await applied).json();
    expect(receipt.data.success_count).toBe(5);
    expect(receipt.operations[3].description).toContain('across x=8');
    expect(receipt.operations[4].description).toContain('across y=18');
    const copy = receipt.operations[2].entity_handle;
    expect(copy).not.toBe('100');
    const pending = page.waitForEvent('download');
    await page.getByRole('button', { name: 'Download Edited DXF' }).click();
    const dest = info.outputPath('transformed.dxf');
    await (await pending).saveAs(dest);
    const bytes = await readFile(dest);
    expect(createHash('sha256').update(bytes).digest('hex')).toBe(receipt.data.output_sha256);
    const geometry = lineGeometry(bytes.toString());
    function checkLine(line, coordinates) {
      coordinates.forEach((n, i) => expect(line[[10, 20, 11, 21][i]]).toBeCloseTo(n, 8));
    }
    checkLine(geometry.get('100'), [7, 16, 9, 14]);
    checkLine(geometry.get(copy), [14, 17, 12, 19]);
    const original = lineGeometry(source.buffer.toString());
    for (const [handle, line] of original) if (handle !== '100') expect(geometry.get(handle)).toEqual(line);
    expect((await (await post('/api/undo')).json()).undone).toBe(true);
    const download = async () =>
      lineGeometry(
        (
          await (await page.request.get('/api/download', { headers, params: { session_id } })).body()
        ).toString(),
      );
    expect(await download()).toEqual(original);
    expect((await (await post('/api/redo')).json()).redone).toBe(true);
    expect(await download()).toEqual(geometry);
    const issued = await page.request.get('/api/dxf', { headers, params: { session_id, type: 'original' } });
    expect(await issued.body()).toEqual(source.buffer);
    await info.attach('transformed.dxf', { path: dest, contentType: 'application/dxf' });
  },
);

test(
  'review a mirrored raised arc at its world position',
  { tag: '@seeded-workstation' },
  async ({ page }, info) => {
    const source = drawing('raised-arc.dxf', 0, 0, undefined, [
      0,
      'ARC',
      5,
      '200',
      8,
      '0',
      10,
      3,
      20,
      4,
      30,
      7,
      40,
      2,
      50,
      0,
      51,
      90,
    ]);
    await page.goto('/');
    const loading = page.waitForResponse((r) => r.url().endsWith('/api/upload'));
    await page.getByTestId('file-upload-input').setInputFiles(source);
    const upload = await loading;
    const { session_id } = await upload.json();
    const headers = { Authorization: await upload.request().headerValue('authorization') };
    const viewer = page.getByTestId('dxf-viewer');
    const canvas = viewer.locator('canvas');
    await expect(canvas).toBeVisible();
    await expect(viewer.locator('.dxf-viewer__overlay')).toHaveCount(0);
    await page.getByTestId('chat-textarea').fill('mirror 200 across x=10 then move 200 by (2,-1)');
    await page.getByTestId('chat-send').click();
    const reviewed = page.waitForResponse((r) => r.url().endsWith('/api/v2/preview'));
    await page.getByRole('button', { name: 'Review Selected' }).click();
    const operations = (await (await reviewed).json()).operations;
    const [mirror, move] = operations;
    expect(mirror.before_state.position).toEqual({ x: 3, y: 4, z: 7 });
    expect(mirror.after_state).toMatchObject({
      position: { x: 17, y: 4, z: 7 },
      start: { x: 15, y: 4, z: 7 },
      end: { x: 17, y: 6, z: 7 },
      angle_space: 'OCS',
      normal: { x: 0, y: 0, z: -1 },
    });
    expect(move.before_state.position).toEqual(mirror.after_state.position);
    expect(move.after_state.position).toEqual({ x: 19, y: 3, z: 7 });
    const row = page.getByTestId('edit-op-item').nth(1);
    await expect(row).toContainText('"x":19,"y":3,"z":7');
    await row.click();
    const click = page.waitForRequest((r) => r.url().endsWith('/api/entities/near'));
    await canvas.click();
    const query = (await click).postDataJSON();
    expect(Math.abs(query.x - 19)).toBeLessThan(query.radius / 4);
    expect(Math.abs(query.y - 3)).toBeLessThan(query.radius / 4);
    const applied = page.waitForResponse((r) => r.url().endsWith('/api/v2/apply'));
    await page.getByRole('button', { name: 'Approve & Apply' }).click();
    const receipt = (await (await applied).json()).data;
    expect(receipt.success_count).toBe(2);
    const pending = page.waitForEvent('download');
    await page.getByRole('button', { name: 'Download Edited DXF' }).click();
    const dest = info.outputPath('review-world.dxf');
    await (await pending).saveAs(dest);
    const output = await readFile(dest);
    expect(createHash('sha256').update(output).digest('hex')).toBe(receipt.output_sha256);
    expect(lineGeometry(output.toString())).toEqual(lineGeometry(source.buffer.toString()));
    const original = await page.request.get('/api/dxf', {
      headers,
      params: { session_id, type: 'original' },
    });
    expect(await original.body()).toEqual(source.buffer);
    await info.attach('review-world.dxf', { path: dest, contentType: 'application/dxf' });

    await page.goto('/');
    const reopening = page.waitForResponse((r) => r.url().endsWith('/api/upload'));
    const ready = page.waitForResponse(
      (r) => r.url().includes('/api/dxf?') && r.url().includes('type=original'),
    );
    await page.getByTestId('file-upload-input').setInputFiles(dest);
    const reopened = await (await reopening).json();
    expect(reopened.session_id).not.toBe(session_id);
    await ready;
    await expect(canvas).toBeVisible();
    await expect(viewer.locator('.dxf-viewer__overlay')).toHaveCount(0);
    const correct = await pickWorldPoint(page, canvas, 17, 3);
    expect(correct.query.session_id).toBe(reopened.session_id);
    const arc = correct.hits.find(e => e.handle === '200');
    expect(arc.insert_point).toEqual({ x: 19, y: 3 });
    for (const [key, value] of Object.entries({ minX: 17, minY: 3, maxX: 19, maxY: 5 })) {
      expect(arc.bounds[key]).toBeCloseTo(value, 10);
    }
    const stale = await pickWorldPoint(page, canvas, -17, 3);
    expect(stale.hits.map((e) => e.handle)).not.toContain('200');
  },
);

test(
  'inclined arc renders a selectable stroke in plan view',
  { tag: '@seeded-workstation' },
  async ({ page }, info) => {
    // Fixed opposite corners center the canvas at the WCS midpoint of the red arc.
    const groups = [
      0,
      'SECTION',
      2,
      'ENTITIES',
      0,
      'LINE',
      5,
      '100',
      8,
      '0',
      10,
      -20,
      20,
      -28,
      11,
      -19,
      21,
      -27,
      0,
      'LINE',
      5,
      '101',
      8,
      '0',
      10,
      20,
      20,
      12,
      11,
      19,
      21,
      11,
      0,
      'ARC',
      5,
      '200',
      8,
      '0',
      62,
      1,
      10,
      0,
      20,
      0,
      30,
      0,
      40,
      10,
      50,
      45,
      51,
      135,
      210,
      0,
      220,
      0.6,
      230,
      0.8,
      0,
      'ENDSEC',
      0,
      'EOF',
      '',
    ];
    const source = Buffer.from(groups.join('\n'));
    await page.goto('/');
    const pending = page.waitForResponse(
      (r) => r.url().includes('/api/dxf?') && r.url().includes('plan_view=true'),
    );
    await page
      .getByTestId('file-upload-input')
      .setInputFiles({ name: 'tilted.dxf', mimeType: 'application/dxf', buffer: source });
    const plan = await pending;
    expect(plan.ok()).toBeTruthy();
    expect(await plan.body()).not.toEqual(source);
    const viewer = page.getByTestId('dxf-viewer');
    const canvas = viewer.locator('canvas');
    await expect(canvas).toBeVisible();
    await expect(viewer.locator('.dxf-viewer__overlay')).toHaveCount(0);
    const raster = await canvas.screenshot({ path: info.outputPath('tilted-plan.png') });
    // Read pixels from the actual WebGL screenshot before selection overlays are shown.
    const centerHasRed = await page.evaluate(async (encoded) => {
      const image = new Image();
      image.src = 'data:image/png;base64,' + encoded;
      await image.decode();
      const bitmap = document.createElement('canvas');
      bitmap.width = image.width;
      bitmap.height = image.height;
      const ctx = bitmap.getContext('2d');
      ctx.drawImage(image, 0, 0);
      const pixels = ctx.getImageData(
        Math.floor(image.width / 2) - 4,
        Math.floor(image.height / 2) - 4,
        9,
        9,
      ).data;
      return pixels.some(
        (value, i) => i % 4 === 0 && value > 80 && value > pixels[i + 1] + 45 && value > pixels[i + 2] + 45,
      );
    }, raster.toString('base64'));
    expect(centerHasRed).toBe(true);
    const pick = await pickWorldPoint(page, canvas, 0, -8);
    expect(pick.hits[0].handle).toBe('200');
    expect(pick.hits[0].bounds.minY).toBeCloseTo(-8, 8);
    expect((await pickWorldPoint(page, canvas, 0, 10)).hits).toEqual([]);
    const auth = await plan.request().headerValue('authorization');
    const raw = await page.request.get('/api/dxf', {
      headers: { Authorization: auth },
      params: { session_id: pick.query.session_id, type: 'original' },
    });
    expect(await raw.body()).toEqual(source);
    await info.attach('tilted-plan.dxf', { body: await plan.body(), contentType: 'application/dxf' });
  },
);

test('retain locked survey control while approving an adjacent edit', { tag: '@seeded-workstation' }, async ({ page }, info) => {
  const seed = path.resolve(import.meta.dirname, '../../../tests/fixtures/revision/locked-survey.dxf');
  const original = await readFile(seed);
  await page.goto('/');
  const upload = page.waitForResponse(r => r.url().endsWith('/api/upload'));
  await page.getByTestId('file-upload-input').setInputFiles(seed);
  const uploaded = await upload;
  const { session_id } = await uploaded.json();
  const headers = { Authorization: await uploaded.request().headerValue('authorization') };
  const prompt = page.getByTestId('chat-textarea');
  const planned = page.waitForResponse(r => r.url().endsWith('/api/v2/prompt'));
  await prompt.fill('move 31 by (8,0) then move 32 by (8,0)');
  await page.getByTestId('chat-send').click();
  const plan = await (await planned).json();
  expect(plan.validation.blockers).toEqual([{ message: 'Cannot edit entity on protected layer: Survey Control' }]);
  await info.attach('survey-plan.json', { body: JSON.stringify(plan), contentType: 'application/json' });
  const blocked = await page.request.post('/api/apply', { headers, data: { session_id, selected_ops: [0, 1] } });
  expect(blocked.status()).toBe(422);
  expect(await blocked.text()).toContain('Survey Control');
  const issued = await page.request.get('/api/dxf', { headers, params: { session_id, type: 'original' } });
  expect(await issued.body()).toEqual(original);
  await page.locator('.op-item__checkbox').first().uncheck();
  await page.getByRole('button', { name: 'Review Selected' }).click();
  const applied = page.waitForResponse(r => r.url().endsWith('/api/v2/apply'));
  await page.getByRole('button', { name: 'Approve & Apply' }).click();
  const receipt = (await (await applied).json()).data;
  expect(receipt.success_count).toBe(1);
  const download = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Download Edited DXF' }).click();
  const output = info.outputPath('survey-reviewed.dxf');
  await (await download).saveAs(output);
  const edited = await readFile(output);
  expect(createHash('sha256').update(edited).digest('hex')).toBe(receipt.output_sha256);
  expect(lineGeometry(edited.toString()).get('31')).toEqual(lineGeometry(original.toString()).get('31'));
  expect(lineGeometry(edited.toString()).get('32')).toEqual({10: 8, 20: 10, 11: 28, 21: 10});
  await info.attach('survey-reviewed.dxf', { path: output, contentType: 'application/dxf' });
});
