// @ts-check
import { test, expect } from '@playwright/test';
import path from 'path';
import { createHash } from 'node:crypto';
import { readFile } from 'node:fs/promises';

const FIXTURES = path.resolve(import.meta.dirname, '..', '..', '..', 'tests', 'fixtures');

function pdfActions(panel, page, info) {
  const click = name => panel.getByRole('button', { name, exact: true }).click();
  // Native parsing can outlast a UI assertion. Arm the listener before the action.
  const redline = async (action, status = 200) => {
    const [response] = await Promise.all([
      page.waitForResponse(r => r.request().method() === 'POST' && new URL(r.url()).pathname === '/api/pdf/redline'),
      action(),
    ]);
    expect(response.status()).toBe(status);
  };
  const trace = async coords => {
    for (const [x, y] of coords) {
      await panel.getByLabel('Page X').fill(String(x));
      await panel.getByLabel('Page Y').fill(String(y));
      await click('Add point');
    }
  };
  const download = async (button, name, contentType = 'application/json') => {
    const event = page.waitForEvent('download');
    await click(button);
    const dest = info.outputPath(name);
    await (await event).saveAs(dest);
    await info.attach(name, { path: dest, contentType });
  };
  return { click, trace, download, redline };
}

for (const filename of ['simple_geometry.pdf', 'structural_plan.pdf']) {
  test(`review the source page and imported geometry of ${filename}`, async ({ page }) => {
    await page.goto('/');
    await page.getByTestId('file-upload-input').setInputFiles(path.join(FIXTURES, 'test_pdfs', filename));

    await expect(page.getByRole('tab', { name: 'Source PDF' })).toHaveAttribute('aria-selected', 'true');
    const source = page.getByRole('img', { name: 'Original PDF page 1' });
    await expect(source).toBeVisible();
    await expect.poll(() => source.locator('image').evaluate(async el => { const img = new Image(); img.src = el.getAttribute('href'); await img.decode(); return img.naturalWidth; })).toBeGreaterThan(0);
    await page.getByRole('tab', { name: 'Imported geometry' }).click();
    await expect(page.getByTestId('dxf-viewer')).toBeVisible();
    await page.getByRole('tab', { name: 'Source PDF' }).click();
    await expect(source).toBeVisible();

    // Replacing the source must switch the panel back to the native DXF viewer.
    await page.locator('.workspace__upload-bar input[type=file]').setInputFiles(
      path.join(FIXTURES, 'revision', 'clean', 'master.dxf'),
    );
    await expect(page.getByRole('tab', { name: 'Original', exact: true })).toHaveAttribute('aria-selected', 'true');
    await expect(page.getByTestId('dxf-viewer')).toBeVisible();
    await expect(source).toHaveCount(0);
  });
}

test('calibrate a revised PDF sheet and hand off a verified length', { tag: '@seeded-workstation' }, async ({ page }, info) => {
  const slab = path.resolve(FIXTURES, '../../src/cad_dxf_agent/examples/slab');
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.goto('/');
  await page.getByTestId('file-upload-input').setInputFiles(path.join(slab, 'addendum.pdf'));
  const panel = page.getByLabel('PDF source', { exact: true });
  await expect(panel.getByLabel('PDF page number')).toHaveValue('1');
  await page.route('**/api/pdf/page?**', route => route.fulfill({ status: 503, json: { detail: 'Page rendering interrupted.' } }), { times: 1 });
  await panel.getByRole('button', { name: 'Next page' }).click();
  await expect(panel.getByRole('alert')).toHaveText('Page rendering interrupted.');
  await expect(panel.getByRole('img')).toHaveCount(0);
  await panel.getByRole('button', { name: 'Retry page' }).click();
  const sheet = panel.getByRole('img', { name: 'Original PDF page 2 drawing preview' });
  await expect(sheet).toBeVisible();
  await expect(panel.getByRole('button', { name: 'Measure length' })).toBeDisabled();
  const add = async (x, y) => {
    await panel.getByLabel('Page X').fill(String(x));
    await panel.getByLabel('Page Y').fill(String(y));
    await panel.getByRole('button', { name: 'Add point' }).click();
  };
  await panel.getByRole('button', { name: 'Calibrate viewport' }).click();
  await add(80, 80); await add(320, 300); await add(100, 94); await add(300, 94);
  await panel.getByLabel('Known distance').fill('40');
  await panel.getByRole('button', { name: 'Confirm scale' }).click();
  await expect(panel.getByText('1 calibrated viewport on this page')).toBeVisible();
  const download = async (button, name) => {
    const pending = page.waitForEvent('download');
    await panel.getByRole('button', { name: button }).click();
    const target = info.outputPath(name);
    await (await pending).saveAs(target);
    await info.attach(name, { path: target, contentType: 'application/json' });
    return target;
  };
  const scale = await download('Save calibration', 'pdf-ruler-calibration.json');
  await panel.getByRole('button', { name: 'Previous page' }).click();
  await expect(panel.getByRole('button', { name: 'Measure length' })).toBeDisabled();
  await panel.getByRole('button', { name: 'Next page' }).click();
  await panel.getByRole('button', { name: 'Measure length' }).click();
  await page.getByTitle('Rotate right 90°').click();
  await page.setViewportSize({ width: 1100, height: 900 });
  await panel.getByRole('button', { name: 'View actual size' }).click();
  const screen = await sheet.locator('g').evaluate(g => {
    const point = new DOMPoint(100, 120).matrixTransform(g.getScreenCTM());
    return { x: point.x, y: point.y };
  });
  await page.mouse.click(screen.x, screen.y);
  const marker = sheet.locator('circle');
  await expect(marker).toHaveCount(1);
  expect(Math.abs(Number(await marker.getAttribute('cx')) - 100)).toBeLessThan(2);
  expect(Math.abs(Number(await marker.getAttribute('cy')) - 120)).toBeLessThan(2);
  await panel.getByRole('button', { name: 'Undo point' }).click();
  await panel.getByRole('button', { name: 'Fit page' }).click();
  await page.getByTitle('Rotate left 90°').click();
  await add(100, 120); await add(100, 280);
  await panel.getByRole('button', { name: 'Calculate length' }).click();
  await expect(panel.getByText('32 ft', { exact: true })).toBeVisible();
  await download('Save measurement', 'pdf-ruler-length.json');
  const screenshot = info.outputPath('measured-slab-depth.png');
  await page.screenshot({ path: screenshot });
  await info.attach('measured-slab-depth', { path: screenshot, contentType: 'image/png' });
  await panel.locator('summary').filter({hasText: '1 calibrated viewport'}).click();
  await panel.getByRole('button', { name: 'Remove viewport' }).click();
  await expect(panel.getByRole('button', { name: 'Measure length' })).toBeDisabled();

  await panel.getByLabel('Open calibration').setInputFiles(scale);
  await expect(panel.getByRole('button', { name: 'Measure length' })).toBeEnabled();
  await page.getByRole('tab', { name: 'Imported geometry' }).click();
  await expect(page.getByTestId('dxf-viewer')).toBeVisible();
  await page.getByRole('tab', { name: 'Source PDF' }).click();
  await expect(panel.getByLabel('PDF page number')).toHaveValue('2');
  await page.locator('.workspace__upload-bar input[type=file]').setInputFiles(path.join(slab, 'slab.pdf'));
  await expect(panel.getByLabel('PDF page number')).toHaveValue('1');
  await panel.getByLabel('Open calibration').setInputFiles(scale);
  await expect(panel.getByRole('alert')).toContainText('different source revision');
  await expect(panel.getByRole('button', { name: 'Measure length' })).toBeDisabled();
  await info.attach('pdf-browser-errors', { body: JSON.stringify(errors), contentType: 'application/json' });
  expect(errors).toEqual([]);
});

test('trace a slab and correct opening deductions on the original PDF', { tag: '@seeded-workstation' }, async ({ page }, info) => {
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.goto('/');
  const slab = path.resolve(FIXTURES, '../../src/cad_dxf_agent/examples/slab/slab.pdf');
  await page.getByTestId('file-upload-input').setInputFiles(slab);
  const panel = page.getByLabel('PDF source', { exact: true });
  const { click, trace, download } = pdfActions(panel, page, info);
  await expect(panel.getByRole('button', { name: 'Measure area' })).toBeDisabled();
  await click('Calibrate viewport');
  await trace([[50, 80], [520, 440], [100, 94], [500, 94]]);
  await panel.getByLabel('Known distance').fill('40');
  await click('Confirm scale');
  await download('Save calibration', 'pdf-area-calibration.json');
  await click('Measure area');
  await trace([[100, 120], [500, 120], [500, 420], [100, 420]]);
  await click('Calculate area');
  await expect(panel.getByText('1200 ft² net')).toBeVisible();

  await click('Edit outlines');
  await click('Add opening');
  await trace([[170, 180], [230, 180], [230, 280], [100, 280]]);
  await click('Calculate area');
  await expect(panel.getByRole('alert')).toContainText('strictly inside');
  await expect(panel.getByRole('button', { name: 'Save measurement' })).toHaveCount(0);
  await click('Undo point');
  await trace([[170, 280]]);
  await click('Add opening');
  await trace([[385, 295], [425, 295], [425, 345], [385, 345]]);
  await click('Add opening');
  await click('Remove opening');
  await panel.getByLabel('Outline', { exact: true }).selectOption('0');
  await expect(panel.getByLabel('Picked PDF coordinates')).toContainText('(100, 420)');
  await click('Calculate area');
  for (const label of ['1120 ft² net', '1200 ft² gross', '80 ft² deducted', 'Opening 1 · 60 ft²', 'Opening 2 · 20 ft²']) {
    await expect(panel.getByText(label, { exact: true })).toBeVisible();
  }
  await expect(panel.locator('svg polygon')).toHaveCount(3);
  await download('Save measurement', 'pdf-area-measurement.json');
  await info.attach('measured-slab-openings', { body: await page.screenshot(), contentType: 'image/png' });
  await info.attach('pdf-area-browser-errors', { body: JSON.stringify(errors), contentType: 'application/json' });
  expect(errors).toEqual([]);
});

test('correct a routed PDF takeoff and export its ordered legs', { tag: '@seeded-workstation' }, async ({ page }, info) => {
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.goto('/');
  const slab = path.resolve(FIXTURES, '../../src/cad_dxf_agent/examples/slab/slab.pdf');
  await page.getByTestId('file-upload-input').setInputFiles(slab);
  const panel = page.getByLabel('PDF source', { exact: true });
  const { click, trace, download } = pdfActions(panel, page, info);
  await expect(panel.getByRole('button', { name: 'Measure route' })).toBeDisabled();
  await click('Calibrate viewport');
  await trace([[50, 80], [520, 440], [100, 94], [500, 94]]);
  await panel.getByLabel('Known distance').fill('40');
  await click('Confirm scale');
  await download('Save calibration', 'pdf-route-calibration.json');
  await click('Measure route');
  await trace([[100, 120], [500, 420]]);
  await click('Calculate route');
  await expect(panel.getByText('50 ft total')).toBeVisible();
  await click('Edit route');
  const action = panel.getByLabel('Pick action', { exact: true });
  const vertex = panel.getByLabel('Route point', { exact: true });
  await action.selectOption('insert');
  await vertex.selectOption('0');
  await trace([[500, 120]]);
  const line = panel.locator('polyline.pdf-ruler__line');
  await expect(line).toHaveAttribute('points', '100,120 500,120 500,420');
  await action.selectOption('replace');
  await vertex.selectOption('1');
  const sheet = panel.getByRole('img', { name: 'Original PDF page 1 drawing preview' });
  await sheet.scrollIntoViewIfNeeded();
  const target = await sheet.locator('g').evaluate(g => {
    const p = new DOMPoint(400, 180).matrixTransform(g.getScreenCTM());
    return { x: p.x, y: p.y };
  });
  await page.mouse.click(target.x, target.y);
  const second = sheet.locator('circle').nth(1);
  await expect.poll(async () => Math.abs(Number(await second.getAttribute('cx')) - 400)).toBeLessThan(3);
  await click('Undo route edit');
  await action.selectOption('replace');
  await vertex.selectOption('1');
  await click('Remove point');
  await expect(line).toHaveAttribute('points', '100,120 500,420');
  await click('Undo route edit');
  await trace([[500, 420]]);
  await click('Calculate route');
  await expect(panel.getByRole('alert')).toContainText('consecutive path vertices must be distinct');
  await expect(panel.getByRole('button', { name: 'Save measurement' })).toHaveCount(0);
  await click('Undo route edit');
  await click('Calculate route');
  await expect(panel.getByText('70 ft total')).toBeVisible();
  await panel.getByText('2 legs', { exact: true }).click();
  await expect(panel.getByLabel('Route legs').getByRole('listitem')).toHaveText([
    'Point 1 to 2 · 40 ft', 'Point 2 to 3 · 30 ft',
  ]);
  await download('Save measurement', 'pdf-route-measurement.json');
  await info.attach('measured-route', { body: await page.screenshot(), contentType: 'image/png' });
  await click('Edit route');
  await panel.getByLabel('Route unit').selectOption('m');
  await click('Calculate route');
  await expect(panel.getByText('21.336 m total')).toBeVisible();
  await info.attach('pdf-route-browser-errors', { body: JSON.stringify(errors), contentType: 'application/json' });
  expect(errors).toEqual([]);
});

test('reopen verified PDF quantities on the saved sheet and hand off a marked review', { tag: '@seeded-workstation' }, async ({ page }, info) => {
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  const saved = path.join(FIXTURES, 'pdf_review');
  const slab = path.resolve(FIXTURES, '../../src/cad_dxf_agent/examples/slab');
  await page.goto('/');
  await page.getByTestId('file-upload-input').setInputFiles(path.join(slab, 'addendum.pdf'));
  const panel = page.getByLabel('PDF source', { exact: true });
  const { click, download, trace } = pdfActions(panel, page, info);
  const number = panel.getByLabel('PDF page number');
  const open = panel.getByLabel('Open measurement', { exact: true });
  const verified = panel.getByText('Verified saved measurement · Page 2');
  await expect(number).toHaveValue('1');
  await expect(open).toBeDisabled();
  await panel.getByLabel('Open calibration').setInputFiles(path.join(saved, 'calibration.json'));
  await open.setInputFiles(path.join(saved, 'length.json'));
  await expect(number).toHaveValue('2');
  await expect(verified).toBeVisible();
  const sheet = panel.getByRole('img', { name: 'Original PDF page 2 drawing preview' });
  await expect(sheet.locator('circle')).toHaveCount(2);
  await expect(sheet.locator('circle').last()).toHaveAttribute('cy', '280');
  await expect(panel.getByText('32 ft', { exact: true })).toBeVisible();
  await download('Save marked PDF', 'pdf-marked-review.pdf', 'application/pdf');
  await download('Save measurement', 'pdf-reviewed-measurement.json');
  await download('Save calibration', 'pdf-reviewed-calibration.json');
  await info.attach('reviewed-original-sheet', { body: await page.screenshot(), contentType: 'image/png' });

  const altered = JSON.parse(await readFile(path.join(saved, 'length.json'), 'utf8'));
  altered.physical_length = 100;
  await open.setInputFiles({ name: 'altered.json', mimeType: 'application/json', buffer: Buffer.from(JSON.stringify(altered)) });
  await expect(panel.getByRole('alert')).toContainText('saved physical_length differs');
  await expect(verified).toHaveCount(0);
  await expect(panel.getByRole('button', { name: 'Save marked PDF' })).toHaveCount(0);

  await open.setInputFiles(path.join(saved, 'route.json'));
  await expect(panel.getByText('21.9456 m total')).toBeVisible();
  await click('Edit route');
  await expect(panel.getByLabel('Route unit')).toHaveValue('m');
  await trace([[300, 120]]);
  await click('Calculate route');
  await expect(panel.getByText('31.6992 m total')).toBeVisible();
  await expect(verified).toHaveCount(0);

  await open.setInputFiles(path.join(saved, 'area.json'));
  await expect(sheet.locator('polygon')).toHaveCount(3);
  await click('Edit outlines');
  await expect(panel.getByLabel('Area unit')).toHaveValue('m');
  await panel.getByLabel('Outline', { exact: true }).selectOption('2');
  await click('Remove opening');
  await panel.getByLabel('Area unit').selectOption('ft');
  await click('Calculate area');
  await expect(panel.getByText('1200 ft² net')).toBeVisible();

  // Navigating while verification is pending must leave the user on the chosen sheet.
  let release;
  const held = new Promise(resolve => { release = resolve; });
  await page.route('**/api/pdf/review', async route => { await held; await route.continue(); }, { times: 1 });
  const sent = page.waitForRequest(request => request.url().endsWith('/api/pdf/review'));
  await open.setInputFiles(path.join(saved, 'length.json'));
  await sent;
  await click('Previous page');
  const done = page.waitForResponse(response => response.url().endsWith('/api/pdf/review'));
  release();
  await done;
  await expect(number).toHaveValue('1');
  await expect(verified).toHaveCount(0);

  await page.locator('.workspace__upload-bar input[type=file]').setInputFiles(path.join(slab, 'slab.pdf'));
  await expect(open).toBeDisabled();
  await panel.getByLabel('Open calibration').setInputFiles(path.join(saved, 'calibration.json'));
  await expect(panel.getByRole('alert')).toContainText('different source revision');
  await info.attach('pdf-review-browser-errors', { body: JSON.stringify(errors), contentType: 'application/json' });
  expect(errors).toEqual([]);
});

test('review printed text on the original PDF and match the revised sheet', { tag: '@seeded-workstation' }, async ({ page }, info) => {
  const slab = path.resolve(FIXTURES, '../../src/cad_dxf_agent/examples/slab');
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.goto('/');
  await page.getByTestId('file-upload-input').setInputFiles(path.join(slab, 'addendum.pdf'));
  const panel = page.getByLabel('PDF source', { exact: true });
  const { click, trace, download } = pdfActions(panel, page, info);
  await click('Next page');
  await click('Review sheet label');
  await trace([[56, 60], [56, 47]]);
  await expect(panel.getByRole('alert')).toContainText('width and height');
  await trace([[25, 45]]);
  await click('Undo point');
  await trace([[27, 47]]);
  const expected = JSON.parse(await readFile(path.join(FIXTURES, 'pdf_review/addendum-sheet-number.json')));
  const ocr = page.waitForResponse(r => r.url().endsWith('/api/pdf/label'));
  await click('Suggest text');
  const suggestion = await (await ocr).json();
  expect(suggestion.status).toBe('suggested');
  expect(suggestion.text.trim()).not.toBe('');
  await expect(panel.getByLabel('Printed text')).toHaveValue(suggestion.text);
  await expect(panel.getByRole('button', { name: 'Save reviewed label' })).toHaveCount(0);
  await panel.getByLabel('Printed text').fill('S-101');
  await click('Confirm label');
  await expect(panel.getByRole('button', { name: 'Save reviewed label' })).toBeVisible();
  await panel.getByLabel('Printed text').fill('S-10');
  await expect(panel.getByRole('button', { name: 'Save reviewed label' })).toHaveCount(0);
  await panel.getByLabel('Printed text').fill('S-101');
  await click('Confirm label');
  await download('Save reviewed label', 'browser-sheet-number.json');
  const downloaded = info.outputPath('browser-sheet-number.json');
  expect(JSON.parse(await readFile(downloaded))).toEqual(expected);
  await click('Undo point');
  await click('Undo point');
  await trace([[73, 47], [196, 60]]);
  await panel.getByLabel('Label field').selectOption('sheet_title');
  await page.route('**/api/pdf/label', route => route.fulfill({
    status: 422, json: { detail: 'OCR found no text in this region; check the selection or transcribe the label manually' },
  }), { times: 1 });
  await click('Suggest text');
  await expect(panel.getByRole('alert')).toContainText('transcribe the label manually');
  await panel.getByLabel('Printed text').fill('Revised slab and openings');
  await click('Confirm label');
  await download('Save reviewed label', 'browser-sheet-title.json');
  const title = info.outputPath('browser-sheet-title.json');
  expect(JSON.parse(await readFile(title))).toEqual(JSON.parse(await readFile(path.join(FIXTURES, 'pdf_review/addendum-sheet-title.json'))));
  await info.attach('confirmed title region', { body: await panel.screenshot(), contentType: 'image/png' });
  await click('Previous page');
  await expect(panel.getByRole('button', { name: 'Save reviewed label' })).toHaveCount(0);
  await page.goto('/');
  await page.getByRole('button', { name: 'Match sheet sets' }).click();
  const dialog = page.getByRole('dialog', { name: 'Match sheet sets' });
  await dialog.getByLabel('Before drawing').setInputFiles(path.join(slab, 'slab.pdf'));
  await dialog.getByLabel('After drawing').setInputFiles(path.join(slab, 'addendum.pdf'));
  await dialog.getByLabel('Before reviewed labels').setInputFiles(path.join(FIXTURES, 'pdf_review/issued-sheet-number.json'));
  await dialog.getByLabel('After reviewed labels').setInputFiles([downloaded, title]);
  const matching = page.waitForResponse(r => r.url().endsWith('/api/sheet-matches'));
  await dialog.getByRole('button', { name: 'Compare sheets' }).click();
  const matched = await matching;
  expect(matched.status()).toBe(200);
  await expect(dialog.getByText('page:1 → page:2')).toBeVisible();
  await dialog.getByText('Match evidence').click();
  await expect(dialog.locator('details[open]')).toContainText('sheet_number:s-101');
  const saving = page.waitForEvent('download');
  await dialog.getByRole('button', { name: 'Download sheet report' }).click();
  const reportFile = info.outputPath('browser-created-label-match.json');
  await (await saving).saveAs(reportFile);
  const report = JSON.parse(await readFile(reportFile));
  expect(report.matches[0]).toMatchObject({ before: 'page:1', after: 'page:2', method: 'automatic' });
  expect(report.after.sheets[1].reviewed_labels).toHaveLength(2);
  await info.attach('browser-created-label-match.json', { path: reportFile, contentType: 'application/json' });
  expect(errors).toEqual([]);
});

for (const trial of [
  {
    name: 'calibrate from a printed architectural dimension and reopen the metric opening',
    source: 'architectural_opening.pdf', unit: 'in', label: '12′-6 ½″',
    invalid: '12′-6 1/0″', normalized: 150.5, measured: 1911.35,
  },
  {
    name: 'calibrate a metric opening from its printed millimeter span',
    source: 'metric_opening.pdf', unit: 'm', label: '2 400 mm',
    invalid: '2,400 mm', normalized: 2.4, measured: 1200,
  },
]) {
  test(trial.name, { tag: '@seeded-workstation' }, async ({ page }, info) => {
    const source = path.join(FIXTURES, 'test_pdfs', trial.source);
    await page.goto('/');
    await page.getByTestId('file-upload-input').setInputFiles(source);
    const panel = page.getByLabel('PDF source', { exact: true });
    const { click, trace, download } = pdfActions(panel, page, info);
    await click('Calibrate viewport');
    await trace([[30, 48], [290, 210], [50, 84], [250, 84]]);
    const input = panel.getByLabel('Known distance');
    await panel.getByLabel('Reference unit').selectOption(trial.unit);
    await input.fill(trial.invalid);
    await click('Confirm scale');
    await expect(panel.getByRole('alert')).toContainText('Enter a positive distance');
    await expect(panel.getByText('Page has no calibrated viewport')).toBeVisible();
    await expect(panel.getByLabel('Picked PDF coordinates')).toContainText('(250, 84)');
    await input.fill(trial.label);
    await click('Confirm scale');
    await expect(panel.getByText('1 calibrated viewport on this page')).toBeVisible();
    await download('Save calibration', 'opening-calibration.json');
    const scale = JSON.parse(await readFile(info.outputPath('opening-calibration.json'), 'utf8'));
    expect(scale.viewports).toHaveLength(1);
    expect(scale.viewports[0]).toMatchObject({ distance: trial.normalized, unit: trial.unit, reference: [[50, 84], [250, 84]] });

    await click('Measure length');
    await trace([[50, 178], [150, 178]]);
    await panel.getByLabel('Length unit').selectOption('mm');
    await click('Calculate length');
    await expect(panel.getByText(trial.measured + ' mm', { exact: true })).toBeVisible();
    await download('Save measurement', 'opening-measurement.json');
    const measured = JSON.parse(await readFile(info.outputPath('opening-measurement.json'), 'utf8'));
    expect(measured.calibrations).toEqual(scale.viewports);
    expect(measured.physical_length).toBeCloseTo(trial.measured, 8);
    await panel.getByLabel('Open measurement').setInputFiles(info.outputPath('opening-measurement.json'));
    await expect(panel.getByText('Verified saved measurement · Page 1')).toBeVisible();
    await download('Save marked PDF', 'opening-review.pdf', 'application/pdf');
    await info.attach('issued-opening.pdf', { path: source, contentType: 'application/pdf' });
  });
}

test('locate native PDF review comments on their issued sheet', { tag: '@seeded-workstation' }, async ({ page }, info) => {
  const seed = path.join(FIXTURES, 'test_pdfs', 'marked-pump-room.pdf');
  const errors = [];
  page.on('pageerror', err => errors.push(err.message));
  await page.goto('/');
  await page.getByTestId('file-upload-input').setInputFiles(seed);
  const panel = page.getByLabel('PDF source', { exact: true });
  const { click, download } = pdfActions(panel, page, info);
  await click('Next page');
  await page.route('**/api/pdf/markups?**', route => route.fulfill({ status: 503, json: { detail: 'Markup request interrupted.' } }), { times: 1 });
  await click('Review markups');
  await expect(panel.getByRole('alert')).toHaveText('Markup request interrupted.');
  await click('Retry markups');
  const pump = panel.getByRole('listitem').filter({ hasText: 'Move pump P-12 by 300 mm' });
  await expect(pump).toContainText('Estimator');
  await pump.getByRole('button', { name: 'Show on sheet' }).click();
  const region = panel.locator('rect[aria-label="Selected markup"]');
  for (const attr of ['x', 'y', 'width', 'height']) await expect(region).toHaveAttribute(attr, '40');
  await expect(panel.getByText('Vérifier Ø80')).toBeVisible();
  await expect(panel.getByText('No visible location on this sheet')).toBeVisible();
  await expect(panel.getByRole('listitem')).toHaveCount(3);
  await info.attach('selected-pump-markup', { body: await page.screenshot(), contentType: 'image/png' });
  await download('Save markup list', 'pump-page-2.json');
  const saved = JSON.parse(await readFile(info.outputPath('pump-page-2.json'), 'utf8'));
  expect(saved.frame).toMatchObject({ page: 2, width: 190, height: 280,
    source_sha256: createHash('sha256').update(await readFile(seed)).digest('hex') });
  expect(saved.markups.map(({ slot, region }) => [slot, region])).toEqual([
    [1, [40, 40, 80, 80]], [3, [0, 0, 20, 20]], [6, null],
  ]);
  await click('Previous page');
  await click('Review markups');
  await expect(panel.getByText('Check drawing index')).toBeVisible();
  await expect(region).toHaveCount(0);
  await expect(pump).toHaveCount(0);
  expect(errors).toEqual([]);
});

test('resolve a duplicate PDF redline and approve its native DXF copy', { tag: '@seeded-workstation' }, async ({ page }, info) => {
  const seed = path.join(FIXTURES, 'revision', 'redline');
  await page.goto('/');
  await page.getByTestId('file-upload-input').setInputFiles(path.join(seed, 'comments.pdf'));
  const panel = page.getByLabel('PDF source', { exact: true });
  const { click, download, redline } = pdfActions(panel, page, info);
  await click('Next page');
  await click('Review markups');
  const mark = panel.getByRole('listitem').filter({ hasText: 'rename TAG to VENT' });
  await mark.getByRole('button', { name: 'Show on sheet' }).click();
  await panel.getByLabel('Original DXF').setInputFiles(path.join(seed, 'issued.dxf'));
  await redline(() => click('Preview edit'));
  await expect(panel.getByRole('button', { name: 'Choose 33' })).toBeVisible();
  await expect(panel.getByRole('button', { name: 'Approve and download DXF' })).toHaveCount(0);
  await click('Choose 39');
  await redline(() => click('Preview edit'));
  await expect(panel.getByText('Change label to “VENT”.')).toBeVisible();
  await download('Save edit preview', 'redline-preview.json');
  const saved = JSON.parse(await readFile(info.outputPath('redline-preview.json'), 'utf8'));
  expect(saved.operation).toMatchObject({ target_handle: '39', target_space: 'Detail', params: { new_text: 'VENT' } });
  expect(saved.markup).toMatchObject({ slot: 2, contents: 'rename TAG to VENT', region: [74, 33, 86, 53] });
  expect(saved.drawing_sha256).toBe(createHash('sha256').update(await readFile(path.join(seed, 'issued.dxf'))).digest('hex'));
  await info.attach('selected native target', { body: await page.screenshot(), contentType: 'image/png' });
  await download('Approve and download DXF', 'redline-edited.dxf', 'application/dxf');
  const dxf = await readFile(info.outputPath('redline-edited.dxf'), 'utf8');
  const texts = new Map();
  let fields = new Map();
  const rows = dxf.trimEnd().split(/\r?\n/);
  for (let i = 0; i < rows.length; i += 2) {
    const code = Number(rows[i]), value = rows[i + 1];
    if (code === 0) {
      if (fields.get(0) === 'TEXT') texts.set(fields.get(5), fields.get(1));
      fields = new Map();
    }
    fields.set(code, value);
  }
  expect(texts.get('39')).toBe('VENT');
  expect(texts.get('33')).toBe('TAG');
  expect(texts.get('32')).toBe('STORE');
});

test('locate a cropped PDF comment in the native model and abstain outside the grid', { tag: '@seeded-workstation' }, async ({ page }, info) => {
  const seed = path.join(FIXTURES, 'revision', 'registration');
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.goto('/');
  await page.getByTestId('file-upload-input').setInputFiles(path.join(seed, 'grid.pdf'));
  const panel = page.getByLabel('PDF source', { exact: true });
  const { click, download, redline } = pdfActions(panel, page, info);
  await click('Review markups');
  async function locate(comment) {
    await panel.getByRole('listitem').filter({ hasText: comment }).getByRole('button', { name: 'Show on sheet' }).click();
    await panel.getByLabel('Original DXF').setInputFiles(path.join(seed, 'grid.dxf'));
    await redline(() => click('Locate comment in model'));
  }
  await locate('Check enclosed footing');
  const location = panel.getByRole('region', { name: 'Native comment location' });
  await expect(location).toContainText('4 shared control labels');
  await location.getByText('Registration controls').click();
  await expect(location).toContainText('Column A4 · 32 · sheet (130, 40) · model (140, 1500)');
  await expect(location).toContainText('Duplicate labels excluded: OFFICE');
  await download('Save comment location', 'grid-location.json');
  const saved = JSON.parse(await readFile(info.outputPath('grid-location.json'), 'utf8'));
  expect(saved.model_corners).toEqual([[430, 1480], [400, 1500], [420, 1530], [450, 1510]]);
  expect(saved.markup.region).toEqual([60, 80, 70, 90]);
  expect(saved.drawing_sha256).toBe(createHash('sha256').update(await readFile(path.join(seed, 'grid.dxf'))).digest('hex'));
  await info.attach('grid model location', { body: await page.screenshot(), contentType: 'image/png' });
  await locate('Check outside footing');
  await expect(location).toContainText('whole comment must lie inside');
  await download('Save comment location', 'grid-outside.json');
  const outside = JSON.parse(await readFile(info.outputPath('grid-outside.json'), 'utf8'));
  expect(outside.status).toBe('needs_review');
  expect(outside.model_corners).toBeNull();
  await expect(panel.getByRole('button', { name: 'Approve and download DXF' })).toHaveCount(0);
  expect(errors).toEqual([]);
});

test('choose intersecting native geometry for a registered redline and approve its move', { tag: '@seeded-workstation' }, async ({ page }, info) => {
  const seed = path.join(FIXTURES, 'revision', 'footprint');
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  await page.goto('/');
  await page.getByTestId('file-upload-input').setInputFiles(path.join(seed, 'piping.pdf'));
  const panel = page.getByLabel('PDF source', { exact: true });
  const { click, download, redline } = pdfActions(panel, page, info);
  await click('Review markups');
  await panel.getByRole('listitem').filter({ hasText: 'Move selected by' }).getByRole('button', { name: 'Show on sheet' }).click();
  await panel.getByLabel('Original DXF').setInputFiles(path.join(seed, 'piping.dxf'));
  await redline(() => click('Locate comment in model'));
  const location = panel.getByRole('region', { name: 'Native comment location' });
  await expect(location.getByRole('button', { name: /from comment/ })).toHaveCount(4);
  await expect(location).toContainText('LINE 3F · Survey · stroke · locked layer');
  await click('Select 3F from comment');
  await redline(() => click('Preview edit'));
  await expect(panel.getByText('Cannot edit entity on protected layer: Survey')).toBeVisible();
  await expect(panel.getByRole('button', { name: 'Approve and download DXF' })).toHaveCount(0);
  await click('Select 3E from comment');
  await redline(() => click('Preview edit'));
  await expect(panel.getByText('Move by X 8, Y -3 (millimeters).')).toBeVisible();
  await download('Save edit preview', 'footprint-preview.json');
  const preview = JSON.parse(await readFile(info.outputPath('footprint-preview.json'), 'utf8'));
  expect(preview.schema_version).toBe(2);
  expect(preview.registration.targets.map(t => t.handle)).toEqual(['3E', '3F', '40', '41']);
  expect(preview.operation.target_handle).toBe('3E');
  await info.attach('footprint targets', { body: await page.screenshot(), contentType: 'image/png' });
  await download('Approve and download DXF', 'footprint-edited.dxf', 'application/dxf');
  const rows = (await readFile(info.outputPath('footprint-edited.dxf'), 'utf8')).trimEnd().split(/\r?\n/);
  const lines = new Map();
  let fields = new Map();
  for (let i = 0; i < rows.length; i += 2) {
    const group = Number(rows[i]);
    if (group === 0) {
      if (fields.get(0) === 'LINE') lines.set(fields.get(5), [10, 20, 11, 21].map(code => Number(fields.get(code))));
      fields = new Map();
    }
    fields.set(group, rows[i + 1]);
  }
  expect(lines.get('3E')).toEqual([419, 1481, 447, 1523]);
  expect(lines.get('3F')).toEqual([454, 1490, 400, 1526]);
  expect(errors).toEqual([]);
});

test('register a scanned piping sheet with reviewer points and replay a native move', { tag: '@seeded-workstation' }, async ({ page }, info) => {
  const seed = path.join(FIXTURES, 'revision', 'footprint');
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  await page.goto('/');
  await page.getByTestId('file-upload-input').setInputFiles(path.join(seed, 'piping-scan.pdf'));
  const panel = page.getByLabel('PDF source', { exact: true });
  const { click, download, redline } = pdfActions(panel, page, info);
  await click('Review markups');
  const show = text => panel.getByRole('listitem').filter({ hasText: text }).getByRole('button', { name: 'Show on sheet' }).click();
  await show('Move selected by (8, -3)');
  await panel.getByLabel('Original DXF').setInputFiles(path.join(seed, 'piping.dxf'));
  await redline(() => click('Locate comment in model'));
  await expect(panel.getByText(/Need four unique shared baseline labels/)).toBeVisible({ timeout: 30000 });
  await panel.getByLabel('Pair sheet and model points manually').check();
  const picks = panel.getByRole('region', { name: 'Manual registration' });
  async function exact(sheetX, sheetY, x, y) {
    for (const [label, value] of [['Sheet X',sheetX],['Sheet Y',sheetY],['Model X',x],['Model Y',y]]) {
      await picks.getByLabel(label, { exact: true }).fill(String(value));
    }
    await click('Add point pair');
  }
  await exact(30,40,440,1300);
  await exact(30,200,760,1780);
  await exact(130,200,460,1980);
  const svg = picks.getByRole('img', { name: 'Pick a registration point on the PDF' });
  await svg.click({ position: await svg.evaluate(el => {
    const p = new DOMPoint(130,40).matrixTransform(el.getScreenCTM());
    const rect = el.getBoundingClientRect();
    return { x: p.x - rect.left - el.clientLeft, y: p.y - rect.top - el.clientTop };
  }) });
  await expect.poll(async () => Math.abs(parseFloat(await picks.getByLabel('Sheet X', { exact: true }).inputValue()) - 130)).toBeLessThan(1.5);
  const canvas = picks.locator('canvas');
  await expect(picks.locator('[title="Point 3"]')).toBeVisible();
  const fourth = await canvas.evaluate(el => {
    const viewer = el.closest('.dxf-viewer');
    const pts = [1,2,3].map(i => {
      const marker = viewer.querySelector('[title="Point ' + i + '"]');
      return [parseFloat(marker.style.left), parseFloat(marker.style.top)];
    });
    return { x: pts[0][0] + pts[2][0] - pts[1][0], y: pts[0][1] + pts[2][1] - pts[1][1] };
  });
  await canvas.click({ position: fourth });
  await expect.poll(async () => Math.abs(parseFloat(await picks.getByLabel('Model X', { exact: true }).inputValue()) - 140)).toBeLessThan(6);
  await click('Add point pair');
  await redline(() => click('Locate comment in model'));
  await expect(panel.getByText('Comment corners mapped to model XY, clockwise from the displayed top left.')).toBeVisible({ timeout: 30000 });
  await download('Save comment location', 'picked-location.json');
  await click('Remove pair 4');
  // Confirm the survey coordinates to remove screen-pixel rounding before approval.
  await exact(130,40,140,1500);
  await redline(() => click('Locate comment in model'));
  await expect(panel.getByText(/4 reviewer control points/)).toBeVisible({ timeout: 30000 });
  await download('Save comment location','manual-location.json');
  await click('Select 3E from comment');
  await redline(() => click('Preview edit'));
  await download('Save edit preview','manual-preview.json');
  const saved = JSON.parse(await readFile(info.outputPath('manual-preview.json'), 'utf8'));
  expect(saved.schema_version).toBe(3);
  expect(saved.registration.registration_method).toBe('reviewer_points');
  expect(saved.registration.model_corners).toEqual([[430,1480],[400,1500],[420,1530],[450,1510]]);
  await info.attach('manual registration and pipe selection', { body: await page.screenshot(), contentType: 'image/png' });
  await download('Approve and download DXF','manual-edited.dxf','application/dxf');
  await show('Move selected by (2, 0)');
  await expect(picks.getByRole('listitem')).toHaveCount(4);
  await redline(() => click('Locate comment in model'));
  await click('Select 3E from comment');
  await redline(() => click('Preview edit'));
  await expect(panel.getByText('Move by X 2, Y 0 (millimeters).')).toBeVisible();
  await click('Remove pair 4');
  await expect(panel.getByRole('button', { name:'Approve and download DXF' })).toHaveCount(0);
  await redline(() => click('Locate comment in model'));
  await expect(panel.getByText('Pair at least four distinct PDF and model points.')).toBeVisible();
  await panel.getByLabel('Original DXF').setInputFiles(path.join(FIXTURES, 'revision', 'registration', 'grid.dxf'));
  await expect(panel.getByLabel('Pair sheet and model points manually')).not.toBeChecked();
  await expect(panel.getByRole('region', { name: 'Native comment location' })).toHaveCount(0);
  await panel.getByLabel('Pair sheet and model points manually').check();
  await expect(picks.getByRole('listitem')).toHaveCount(0);
  expect(errors).toEqual([]);
});

test('reopen archived manual landmarks on a different piping comment', { tag: '@seeded-workstation' }, async ({ page }, info) => {
  const seed = path.join(FIXTURES, 'revision', 'footprint');
  const archived = path.join(seed, 'manual-location-v2.json');
  const saved = JSON.parse(await readFile(archived, 'utf8'));
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  const panel = page.getByLabel('PDF source', { exact: true });
  const { click, download, redline } = pdfActions(panel, page, info);
  const picks = panel.getByRole('region', { name: 'Manual registration' });
  await page.goto('/');
  await page.getByTestId('file-upload-input').setInputFiles(path.join(seed, 'piping-scan.pdf'));
  await click('Review markups');
  await panel.getByRole('listitem').filter({ hasText: 'Move selected by (2, 0)' }).getByRole('button', { name: 'Show on sheet' }).click();
  await panel.getByLabel('Original DXF').setInputFiles(path.join(seed, 'piping.dxf'));
  const restore = panel.getByLabel('Reopen saved manual location');
  await redline(() => restore.setInputFiles(archived));
  await expect(picks.getByRole('listitem')).toHaveCount(4);
  await download('Save comment location', 'reopened-location.json');
  await click('Select 3E from comment');
  await redline(() => click('Preview edit'));
  await expect(panel.getByText('Move by X 2, Y 0 (millimeters).')).toBeVisible();
  await download('Save edit preview', 'reopened-preview.json');
  await download('Approve and download DXF', 'reopened-edited.dxf', 'application/dxf');
  const mismatch = { ...saved, drawing_sha256: '0'.repeat(64) };
  await redline(() => restore.setInputFiles({ name: 'wrong-source.json', mimeType: 'application/json',
    buffer: Buffer.from(JSON.stringify(mismatch)) }), 422);
  await expect(panel.getByRole('alert')).toContainText('this PDF, page and native DXF');
  await expect(picks.getByRole('listitem')).toHaveCount(4);
  await expect(panel.getByRole('button', { name: 'Approve and download DXF' })).toHaveCount(0);
  await redline(() => restore.setInputFiles(archived));
  await expect(panel.getByRole('button', { name: 'Select 3E from comment' })).toBeVisible();
  expect(errors).toEqual([]);
});
