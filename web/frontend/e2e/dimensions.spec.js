// @ts-check
import { expect, test } from '@playwright/test';
import { createHash } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import path from 'node:path';
import DxfParser from 'dxf-viewer/src/parser/DxfParser.js';

async function checkReceipt(page, info, sheet, dest, result, drivers) {
  const download = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Save dimension receipt' }).click();
  const file = info.outputPath('dimension-receipt.json');
  await (await download).saveAs(file);
  await info.attach('dimension-receipt.json', { path: file, contentType: 'application/json' });
  const digest = async filename => createHash('sha256').update(await readFile(filename)).digest('hex');
  expect(JSON.parse(await readFile(file, 'utf8'))).toEqual({
    version: 1, source_sha256: await digest(sheet), output_sha256: await digest(dest),
    drivers, dimension_updates: result.data.dimension_updates,
  });
}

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
    await checkReceipt(page, info, sheet, dest, receipt, ['31']);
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

function checkCurvedDrawing(bytes, changed, isArc) {
  const doc = new DxfParser().parseSync(bytes.toString('utf8'));
  const entity = handle => doc.entities.find(e => e.handle === handle);
  const graphics = (handle, type) => doc.blocks[entity(handle).block].entities.filter(e => e.type === type);
  const angle = changed ? Math.PI / 3 : Math.PI / 2;
  const radius = changed ? 30 : 20;
  expect(doc.entities.filter(e => e.type === 'DIMENSION')).toHaveLength(4);
  expect(Object.keys(doc.blocks).filter(name => name.startsWith('*D'))).toHaveLength(4);
  expect(entity('34').vertices[1]).toMatchObject({ x: 0, y: 40 });
  expect(entity('32').vertices[1].x).toBeCloseTo(40 * Math.cos(angle), 8);
  expect(entity('32').vertices[1].y).toBeCloseTo(40 * Math.sin(angle), 8);
  expect(entity('33').radius).toBe(radius);
  for (const [handle, distance] of [['35', 25], ['4C', 13]]) {
    const dim = entity(handle);
    expect(dim.actualMeasurement).toBeCloseTo(angle, 8);
    const arc = graphics(handle, 'ARC')[0];
    expect(arc.radius).toBeCloseTo(Math.SQRT2 * Number(distance), 8);
    expect(arc.startAngle + arc.endAngle).toBeCloseTo(angle, 8);
    const arrows = graphics(handle, 'INSERT');
    expect(arrows).toHaveLength(2);
    expect(arrows[0].position.x).toBeCloseTo(arc.radius, 8);
    expect(arrows[1].position.y).toBeCloseTo(arc.radius * Math.sin(angle), 8);
    expect(arrows[1].position.x).toBeCloseTo(arc.radius * Math.cos(angle), 8);
  }
  expect(graphics('35', 'MTEXT')[0].text).toBe(changed ? '60°' : '90°');
  expect(graphics('4C', 'MTEXT')[0].text).toBe('FIELD');
  expect(graphics('5E', 'MTEXT')[0].text).toBe('R' + radius);
  expect(graphics('6B', 'MTEXT')[0].text).toBe('%%c' + 2 * radius);
  expect(entity('5E').actualMeasurement).toBe(radius);
  expect(entity('6B').actualMeasurement).toBe(2 * radius);
  const turn = isArc && changed ? Math.PI / 4 : 0;
  if (isArc) {
    const source = entity('33');
    expect(source.type).toBe('ARC');
    expect(source.startAngle).toBeCloseTo((changed ? -15 : 300) * Math.PI / 180, 8);
    expect(source.endAngle).toBeCloseTo((changed ? -60 : 255) * Math.PI / 180, 8);
  }
  const onRim = (point, direction) => {
    expect(point.x).toBeCloseTo(90 + radius * Math.cos(direction + turn), 8);
    expect(point.y).toBeCloseTo(radius * Math.sin(direction + turn), 8);
  };
  onRim(entity('5E').diameterOrRadiusPoint, 0);
  onRim(graphics('5E', 'INSERT')[0].position, 0);
  const arrows = graphics('6B', 'INSERT');
  expect(arrows).toHaveLength(2);
  onRim(arrows[0].position, 4 * Math.PI / 3);
  onRim(arrows[1].position, Math.PI / 3);
}

for (const [name, units] of [
  ['angles-mm', 'Millimeters'], ['angles-in', 'Inches'],
  ['arc-mm', 'Millimeters'], ['arc-in', 'Inches'],
]) {
  const isArc = name.startsWith('arc-');
  const shape = isArc ? 'ARC' : 'circle';
  test(`review angular, radial and diameter edits in ${units} through retry and history (${shape})`,
    { tag: '@seeded-workstation' }, async ({ page }, info) => {
      const sheet = path.resolve(import.meta.dirname, '../../../tests/fixtures/revision/dimensions', name + '.dxf');
      const button = title => page.getByRole('button', { name: title, exact: true });
      const response = route => page.waitForResponse(r => r.url().endsWith('/api/' + route));
      const errors = [];
      page.on('pageerror', e => errors.push(e.message));
      await page.goto('/');
      await page.getByTestId('file-upload-input').setInputFiles(sheet);
      await expect(page.locator('.message--system').filter({ hasText: 'Loaded' })).toBeVisible({ timeout: 30000 });
      await page.getByTestId('chat-textarea').fill(
        'rotate 32 by -30 degrees about (0,0) then scale 33 by 1.5 about (90,0)' +
        (isArc ? ' then rotate 33 by 45 degrees about (90,0)' : ''));
      await page.getByTestId('chat-send').click();
      await button('Review Selected').click();
      const panel = page.getByRole('region', { name: 'Dimension dependencies' });
      await expect(panel.getByText('90° → 60° · Prints “60°”')).toBeVisible();
      await expect(panel.getByText('90° → 60° · Prints “FIELD”')).toBeVisible();
      await expect(panel.getByText(`20 → 30 ${units} · Prints “R30”`)).toBeVisible();
      await expect(panel.getByText(`40 → 60 ${units} · Prints “Ø60”`)).toBeVisible();
      if (isArc) await expect(panel.getByText('ARC 33 · 300° to 255° counterclockwise')).toHaveCount(2);
      await info.attach('Angle review', { body: await page.screenshot(), contentType: 'image/png' });
      const review = page.waitForEvent('download');
      await button('Save dimension review').click();
      const file = info.outputPath(name + '.json');
      await (await review).saveAs(file);
      await info.attach(name + '.json', { path: file, contentType: 'application/json' });
      const report = JSON.parse(await readFile(file, 'utf8'));
      expect(report.edited).toEqual(['32', '33']);
      expect(report.dimensions.map(row => row.associations[0].flags)).toEqual([15, 7, 2, 2]);

      let first, body;
      let approvals = 0;
      page.on('request', r => { if (r.url().endsWith('/api/v2/approve')) approvals++; });
      await page.route('**/api/v2/apply', async route => {
        body = route.request().postDataJSON();
        const applied = await route.fetch();
        expect(applied.ok()).toBeTruthy();
        first = await applied.json();
        await route.abort('connectionreset');
      }, { times: 1 });
      await button('Approve & Apply').click();
      const retry = response('v2/apply');
      await button('Retry apply').click();
      expect(await (await retry).json()).toEqual(first);
      expect(approvals).toBe(1);
      expect(first.data.dimension_updates.map(u => u.handle)).toEqual(['35', '4C', '5E', '6B']);
      const download = page.waitForEvent('download');
      await button('Download Edited DXF').click();
      const dest = info.outputPath(name + '-approved.dxf');
      await (await download).saveAs(dest);
      await info.attach(name + '-approved.dxf', { path: dest, contentType: 'application/dxf' });
      await checkReceipt(page, info, sheet, dest, first, ['32', '33']);
      checkCurvedDrawing(await readFile(dest), true, isArc);
      for (const action of ['Undo', 'Redo']) {
        const restored = response(action.toLowerCase());
        await button(action).click();
        const result = await (await restored).json();
        expect(result[action === 'Undo' ? 'undone' : 'redone']).toBe(true);
        const active = await page.request.get('/api/dxf', { params: { session_id: body.session_id, type: 'edited' } });
        expect(active.ok()).toBeTruthy();
        const restoredBytes = await active.body();
        const filename = name + '-' + action + '.dxf';
        await info.attach(filename, { body: restoredBytes, contentType: 'application/dxf' });
        checkCurvedDrawing(restoredBytes, action === 'Redo', isArc);
        if (action === 'Undo') {
          expect(result.can_undo).toBe(false);
          const stale = await page.request.post('/api/v2/apply', { data: body });
          expect([400, 409]).toContain(stale.status());
        }
      }
      expect(errors).toEqual([]);
    });
}

function checkOrdinates(bytes, changed) {
  const doc = new DxfParser().parseSync(bytes.toString('utf8'));
  const entity = handle => doc.entities.find(e => e.handle === handle);
  const [x, y] = changed ? [65, 40] : [50, 45];
  const datum = changed ? { x: 15, y: 22 } : { x: 10, y: 20 };
  expect(entity('31').vertices[0]).toMatchObject(datum);
  expect(entity('32').center).toMatchObject({ x, y });
  expect(entity('33').center).toMatchObject({ x: 50, y: 45 });
  expect(entity('33').layer).toBe('Survey');
  expect(entity('34').anchorPoint).toMatchObject(datum);
  expect(entity('41').anchorPoint).toMatchObject({ x: 10, y: 20 });
  expect(entity('4E').anchorPoint).toMatchObject(datum);
  expect(entity('4E').linearOrAngularPoint1).toMatchObject({ x: 95, y: 12 });
  for (const [handle, value, text] of [
    ['34', x - datum.x, String(x - datum.x)],
    ['41', y - 20, String(y - 20)],
    ['4E', 95 - datum.x, 'FIELD'],
  ]) {
    const dim = entity(handle);
    const graphics = doc.blocks[dim.block].entities;
    expect(dim.actualMeasurement).toBeCloseTo(Number(value), 8);
    expect(dim.dimensionType).toBe(handle === '41' ? 38 : 102);
    expect(graphics.find(e => e.type === 'MTEXT').text).toBe(text);
    if (handle === '4E') continue;
    const isX = handle === '34';
    expect(dim.linearOrAngularPoint1.x).toBeCloseTo(x, 8);
    expect(dim.linearOrAngularPoint1.y).toBeCloseTo(y, 8);
    expect(dim.linearOrAngularPoint2.x).toBeCloseTo(x + (isX ? 8 : 32), 8);
    expect(dim.linearOrAngularPoint2.y).toBeCloseTo(y + (isX ? 30 : -6), 8);
    const leader = graphics.filter(e => e.type === 'LINE');
    expect(leader).toHaveLength(3);
    expect(leader[0].vertices[0].x).toBeCloseTo(x + (isX ? 0 : 1), 8);
    expect(leader[0].vertices[0].y).toBeCloseTo(y + (isX ? 1 : 0), 8);
  }
}

async function approveAndReplay(page, info, sheet, drivers, reviewName, outputName, check) {
  const button = name => page.getByRole('button', { name, exact: true });
  const response = route => page.waitForResponse(r => r.url().endsWith('/api/' + route));
  const review = page.waitForEvent('download');
  await button('Save dimension review').click();
  await (await review).saveAs(info.outputPath(reviewName));
  const applied = response('v2/apply');
  await button('Approve & Apply').click();
  const reply = await applied;
  expect(reply.ok()).toBeTruthy();
  const result = await reply.json();
  const session = reply.request().postDataJSON().session_id;
  const download = page.waitForEvent('download');
  await button('Download Edited DXF').click();
  const dest = info.outputPath(outputName);
  await (await download).saveAs(dest);
  await checkReceipt(page, info, sheet, dest, result, drivers);
  check(await readFile(dest), true);
  for (const action of ['Undo', 'Redo']) {
    const restored = response(action.toLowerCase());
    await button(action).click();
    expect((await restored).ok()).toBeTruthy();
    const active = await page.request.get('/api/dxf', { params: { session_id: session, type: 'edited' } });
    expect(active.ok()).toBeTruthy();
    const bytes = await active.body();
    await info.attach(action + '.dxf', { body: bytes, contentType: 'application/dxf' });
    check(bytes, action === 'Redo');
  }
}

test('move an ordinate hole and its datum with a fixed Y origin',
  { tag: '@seeded-workstation' }, async ({ page }, info) => {
    const sheet = path.resolve(import.meta.dirname, '../../../tests/fixtures/revision/dimensions/ordinate.dxf');
    const button = name => page.getByRole('button', { name, exact: true });
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.goto('/');
    await page.getByTestId('file-upload-input').setInputFiles(sheet);
    await expect(page.locator('.message--system').filter({ hasText: 'Loaded' })).toBeVisible({ timeout: 30000 });
    await page.getByTestId('chat-textarea').fill('move 32 by (15, -5) then move 31 by (5, 2)');
    await page.getByTestId('chat-send').click();
    await button('Review Selected').click();
    const panel = page.getByRole('region', { name: 'Dimension dependencies' });
    await expect(panel.getByText('Model · ordinate X 34 · linked')).toBeVisible();
    await expect(panel.getByText('Model · ordinate Y 41 · linked')).toBeVisible();
    for (const label of ['40 → 50 Millimeters · Prints “50”', '25 → 20 Millimeters · Prints “20”',
      '85 → 80 Millimeters · Prints “FIELD”']) {
      await expect(panel.getByText(label)).toBeVisible();
    }
    await info.attach('Ordinate review', { body: await page.screenshot(), contentType: 'image/png' });
    await approveAndReplay(page, info, sheet, ['31', '32'], 'dimension-review.json', 'edited.dxf', checkOrdinates);
    expect(errors).toEqual([]);
  });

function checkPlate(bytes, changed, classic) {
  const doc = new DxfParser().parseSync(bytes.toString('utf8'));
  const entity = handle => doc.entities.find(e => e.handle === handle);
  const [x, y] = changed ? [100, 75] : [80, 60];
  const [width, clearance, diagonal, ordinate] = classic ? ['3E', '53', '64', '75'] : ['34', '49', '5A', '6B'];
  const widths = (startWidth, endWidth) => classic ? {} : { startWidth, endWidth };
  if (classic) {
    expect(entity('31').vertices.map(v => v.handle)).toEqual(['33', '34', '35', '36']);
    expect(entity('37').vertices.map(v => v.handle)).toEqual(['39', '3A', '3B', '3C']);
  }
  expect(entity('31')).toMatchObject({ shape: true, vertices: [
    { x: 0, y: 0 }, { x, y: 0, ...widths(x / 80, x / 40), bulge: 0.25 },
    { x, y }, { x: 0, y },
  ] });
  expect(entity(classic ? '37' : '32')).toMatchObject({ layer: 'Survey', shape: true, vertices: [
    { x: 0, y: 0 }, { x: 80, y: 0, ...widths(1, 2), bulge: 0.25 },
    { x: 80, y: 60 }, { x: 0, y: 60 },
  ] });
  expect(entity(classic ? '3D' : '33').vertices[1]).toMatchObject({ x: 120, y: 60 });
  expect(entity(diagonal).linearOrAngularPoint1).toMatchObject({ x: 0, y: 0 });
  expect(entity(diagonal).linearOrAngularPoint2).toMatchObject({ x, y });
  expect(entity(ordinate).linearOrAngularPoint2).toMatchObject({ x: x + 8, y: -36 });
  for (const [handle, value] of [[width, x], [clearance, 120 - x], [diagonal, Math.hypot(x, y)], [ordinate, 10 + x]]) {
    const dim = entity(handle);
    const graphics = doc.blocks[dim.block].entities;
    expect(dim.actualMeasurement).toBeCloseTo(Number(value), 8);
    expect(graphics.find(e => e.type === 'MTEXT').text).toBe(String(value));
    if (handle !== ordinate) expect(graphics.filter(e => e.type === 'INSERT')).toHaveLength(2);
  }
}

for (const name of ['plate', 'classic-plate']) {
  const classic = name === 'classic-plate';
  test('scale ' + name + ' and keep the closing edge, fixed datum and survey distinct',
  { tag: '@seeded-workstation' }, async ({ page }, info) => {
    const sheet = path.resolve(import.meta.dirname, '../../../tests/fixtures/revision/dimensions/' + name + '.dxf');
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.goto('/');
    await page.getByTestId('file-upload-input').setInputFiles(sheet);
    await expect(page.locator('.message--system').filter({ hasText: 'Loaded' })).toBeVisible({ timeout: 30000 });
    await page.getByTestId('chat-textarea').fill('scale 31 by 1.25 about (0,0)');
    await page.getByTestId('chat-send').click();
    await page.getByRole('button', { name: 'Review Selected' }).click();
    const panel = page.getByRole('region', { name: 'Dimension dependencies' });
    for (const label of [classic ? '31 edge 4 end (vertex 33)' : '31 edge 4 end',
      classic ? '31 edge 3 start (vertex 35)' : '31 edge 3 start', '80 → 100 Millimeters · Prints “100”',
      '40 → 20 Millimeters · Prints “20”', '100 → 125 Millimeters · Prints “125”',
      '90 → 110 Millimeters · Prints “110”']) {
      await expect(panel.getByText(label, { exact: true })).toBeVisible();
    }
    await info.attach('Plate review', { body: await page.screenshot(), contentType: 'image/png' });
    await approveAndReplay(page, info, sheet, ['31'], name + '-review.json',
      name + '-approved.dxf', (bytes, changed) => checkPlate(bytes, changed, classic));
    expect(errors).toEqual([]);
  });
}
