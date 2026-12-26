import { expect, test } from '@playwright/test';
import { readFile } from 'node:fs/promises';
import path from 'node:path';

const examples = path.resolve(import.meta.dirname, '../../../src/cad_dxf_agent/bim/examples');
const fixtures = path.resolve(import.meta.dirname, '../../../tests/fixtures/ifc');
const button = (root, name) => root.getByRole('button', { name, exact: true });

async function choose(dialog, reference, moving) {
  await dialog.getByLabel('Reference IFC').setInputFiles(reference);
  await dialog.getByLabel('Moving IFC').setInputFiles(moving);
}

async function download(page, dialog, title, name, info) {
  const event = page.waitForEvent('download', { timeout: 120000 });
  await button(dialog, title).click();
  const output = info.outputPath(name);
  await (await event).saveAs(output);
  await info.attach(name, { path: output, contentType: name.endsWith('.json') ? 'application/json' : 'application/zip' });
  return output;
}

test.describe('IFC4 workstation', { tag: '@ifc-workstation' }, () => {
  test.skip(process.env.CAD_TEST_BIM !== '1', 'Start the optional BIM API with compose.bim.yaml');
  test.beforeEach(async ({ page }) => { test.setTimeout(360000); page.setDefaultTimeout(30000); });

  test('check a beam and duct, record an exception and verify the original handoff', async ({ page }, info) => {
    const errors = [];
    page.on('pageerror', e => errors.push(e.message));
    const list = page.waitForResponse(r => r.url().endsWith('/api/documents'));
    await page.goto('/');
    const library = await list;
    const before = (await library.json()).documents.map(doc => doc.doc_id);
    const auth = await library.request().headerValue('authorization');
    await button(page, 'Open example office plan').click();
    await expect(page.locator('.upload-bar-compact')).toContainText('office-issued.dxf', { timeout: 30000 });
    await button(page, 'Info').click();
    const launcher = button(page, 'Review IFC models');
    await launcher.click();
    const dialog = page.getByRole('dialog', { name: 'IFC coordination' });
    const fixed = path.join(examples, 'beam.ifc');
    const other = path.join(examples, 'duct.ifc');
    await choose(dialog, fixed, other);
    await button(dialog, 'Preview alignment').click();
    await expect(button(dialog, 'Check solids')).toBeDisabled({ timeout: 90000 });
    await dialog.getByRole('checkbox').check();
    await button(dialog, 'Check solids').click();
    await expect(dialog.getByText(/penetration · 0.016 m³/)).toBeVisible({ timeout: 120000 });
    await expect(dialog.getByRole('img', { name: 'Plan · X / Y' })).toBeVisible();
    await info.attach('beam-duct', { body: await dialog.screenshot(), contentType: 'image/png' });
    for (const [side, guid] of [['reference', '0DKNG2EHHHRhOaVweGCaz4'], ['moving', '1lOdSV$qTRnwzsqMCpS5W8']]) {
      await button(dialog, 'Locate ' + side + ' element').click();
      await expect(dialog.getByLabel('Find element')).toHaveValue(guid, { timeout: 90000 });
      await expect(dialog.locator('details[open] summary')).toContainText(guid);
      await button(dialog, 'Close inventory').click();
    }
    await dialog.getByLabel('Reviewer', { exact: true }).fill('MEP');
    await dialog.getByRole('combobox', { name: 'Decision', exact: true }).selectOption('accept');
    await dialog.getByLabel('Reason or next step').fill('RFI-17');
    await button(dialog, 'Record decision').click();
    await expect(dialog.getByText(/Accept exception · MEP/)).toBeVisible({ timeout: 120000 });
    page.once('dialog', async prompt => {
      expect(prompt.message()).toContain('Discard');
      await prompt.dismiss();
    });
    await button(dialog, 'New check').click();
    const saved = await download(page, dialog, 'Download IFC review', 'ifc-review.json', info);
    const json = JSON.parse(await readFile(saved, 'utf8'));
    expect(json.history[0].pair_id).toBe(json.report.results[0].pair_id);
    expect(json.report.violation_count).toBe(1);
    await button(dialog, 'Close').click();
    await expect(launcher).toBeFocused();
    await launcher.click();
    await choose(dialog, fixed, other);
    await dialog.getByLabel('Coordinate frame').selectOption('resume');
    const input = dialog.getByLabel('Saved IFC JSON');
    await input.setInputFiles({
      name: 'edited.json', mimeType: 'application/json',
      buffer: Buffer.from((await readFile(saved, 'utf8')).replace('RFI-17', 'RFI-18')),
    });
    await button(dialog, 'Verify and reopen').click();
    await expect(dialog.getByRole('alert')).toContainText('changed');
    await expect(button(dialog, 'Download BCF issues')).toHaveCount(0);
    await input.setInputFiles(saved);
    await button(dialog, 'Verify and reopen').click();
    await expect(dialog.getByText(/Accept exception · MEP/)).toBeVisible({ timeout: 120000 });
    await download(page, dialog, 'Download BCF issues', 'coordination.bcf', info);
    await page.setViewportSize({ width: 360, height: 740 });
    expect(await dialog.evaluate(node => node.scrollWidth <= node.clientWidth)).toBe(true);
    await info.attach('phone-review', { body: await page.screenshot(), contentType: 'image/png' });
    await button(dialog, 'Close').click();
    await expect(page.locator('.upload-bar-compact')).toContainText('office-issued.dxf', { timeout: 30000 });
    const after = await page.request.get('/api/documents', { headers: { authorization: auth } });
    expect((await after.json()).documents.map(doc => doc.doc_id)).toEqual(before);
    expect(errors).toEqual([]);
  });

  test('transform a millimetre model and retain excluded elements', async ({ page }, info) => {
    await page.goto('/');
    await button(page, 'Review IFC models').click();
    const dialog = page.getByRole('dialog', { name: 'IFC coordination' });
    await choose(dialog, path.join(fixtures, 'plant-m.ifc'), path.join(fixtures, 'plant-mm.ifc'));
    await dialog.getByLabel('Coordinate frame').selectOption('custom');
    await dialog.getByLabel(/3 rows of 4 numbers/).fill('0 -1 0 6\n1 0 0 -13\n0 0 1 -0.5');
    await button(dialog, 'Preview alignment').click();
    await expect(dialog.getByLabel('Reference class')).toBeVisible({ timeout: 90000 });
    await dialog.getByLabel('Reference class').selectOption('IfcBeam');
    await dialog.getByRole('checkbox').check();
    await expect(button(dialog, 'Check solids')).toBeDisabled();
    await dialog.getByLabel('Moving class').selectOption('IfcDuctSegment');
    await button(dialog, 'Check solids').click();
    await expect(dialog.getByText(/containment · 0.08 m³/)).toBeVisible({ timeout: 120000 });
    await download(page, dialog, 'Download IFC review', 'plant-review.json', info);
    await button(dialog, 'Download BCF issues').click();
    await expect(dialog.getByRole('alert')).toContainText('unambiguous GlobalId', { timeout: 120000 });
    await button(dialog, 'New check').click();
    await choose(dialog, path.join(fixtures, 'sleeved-beam.ifc'), path.join(examples, 'duct.ifc'));
    await button(dialog, 'Preview alignment').click();
    await dialog.getByRole('checkbox').check({ timeout: 90000 });
    await button(dialog, 'Check solids').click();
    await expect(dialog.getByText(/total withheld/)).toBeVisible({ timeout: 120000 });
    await expect(button(dialog, 'Download BCF issues')).toBeDisabled();
    await download(page, dialog, 'Download IFC review', 'incomplete.json', info);
  });
});
