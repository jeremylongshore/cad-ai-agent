import { test, expect } from '@playwright/test';

test('open the example office, recover from a failed open, and summarize the plan', { tag: '@seeded-workstation' }, async ({ page }) => {
  const library = page.waitForResponse(res => res.url().endsWith('/api/documents') && res.request().method() === 'GET');
  await page.goto('/');
  const original = await library;
  const ids = body => body.documents.map(doc => doc.doc_id).sort();
  const initialIds = ids(await original.json());
  const open = page.getByRole('button', { name: 'Open example office plan' });
  await page.route('**/api/examples/office', route => route.fulfill({
    status: 503, contentType: 'application/json', body: JSON.stringify({ detail: 'Example temporarily unavailable' }),
  }), { times: 1 });
  await open.click();
  await expect(page.getByText('Example temporarily unavailable')).toBeVisible();
  await expect(open).toBeEnabled();

  await open.click();
  await expect(page.locator('.upload-bar-compact')).toContainText('office-issued.dxf');
  await expect(page.locator('.message--system')).toContainText('Summarize this drawing');
  const prompt = page.getByTestId('chat-textarea');
  const summary = page.waitForResponse(res => res.url().endsWith('/api/v2/prompt'));
  await prompt.fill('Summarize this drawing');
  await prompt.press('Enter');
  const result = await (await summary).json();
  expect(result.task_family).toBe('summary');
  expect(result.data.entity_count).toBe(6);
  expect(result.data.total_area).toBe(600);
  await expect(page.getByRole('region', { name: 'Drawing summary' })).toContainText('600 square feet');
  const auth = await original.request().headerValue('authorization');
  const after = await page.request.get(original.url(), { headers: auth ? { Authorization: auth } : {} });
  expect(after.ok()).toBe(true);
  expect(ids(await after.json())).toEqual(initialIds);
  await expect(page.getByRole('region', { name: 'Drawing summary' })).toContainText('6 entities');
  await expect(page.getByRole('region', { name: 'Drawing summary' })).toContainText('EXTERIOR');
});

test('open and use the workstation at phone and tablet sizes', { tag: '@seeded-workstation' }, async ({ page }, info) => {
  const errors = [];
  page.on('pageerror', err => errors.push(err.message));
  await page.goto('/');
  const open = page.getByRole('button', { name: 'Open example office plan' });
  const launch = page.getByRole('button', { name: 'Compare PDF quantities' });
  async function fits(locator, width) {
    await locator.scrollIntoViewIfNeeded();
    const box = await locator.boundingBox();
    expect(box.width).toBeGreaterThan(0);
    expect(box.x).toBeGreaterThanOrEqual(0);
    expect(box.x + box.width).toBeLessThanOrEqual(width + 1);
    await expect(locator).toBeInViewport();
  }
  for (const [width, height] of [[320, 568], [390, 844], [667, 375], [768, 1024], [1280, 800]]) {
    await page.setViewportSize({ width, height });
    for (const control of [page.getByTestId('file-upload-dropzone'), open, launch]) await fits(control, width);
  }
  await page.setViewportSize({ width: 320, height: 568 });
  await open.click();
  await expect(page.locator('.upload-bar-compact__filename')).toHaveText('office-issued.dxf');
  const toggle = page.getByRole('button', { name: 'Info', exact: true });
  await toggle.click();
  await expect(page.getByRole('button', { name: 'Hide Info' })).toHaveAttribute('aria-expanded', 'true');
  await fits(launch, 320);
  await launch.click();
  await page.getByRole('dialog').getByRole('button', { name: 'Close' }).click();
  await page.getByRole('button', { name: 'Hide Info' }).click();
  for (const [width, height] of [[320, 568], [390, 844], [667, 375]]) {
    await page.setViewportSize({ width, height });
    for (const control of [page.locator('.upload-bar-compact__filename'), toggle,
      page.getByRole('button', { name: 'Replace file' }), page.locator('.workspace__main'),
      page.getByTestId('chat-textarea'), page.getByRole('button', { name: 'Send', exact: true })]) {
      await fits(control, width);
    }
  }
  await page.getByTestId('chat-textarea').fill('Summarize this drawing');
  await page.getByRole('button', { name: 'Send', exact: true }).click();
  const summary = page.getByRole('region', { name: 'Drawing summary' });
  await expect(summary).toContainText('6 entities');
  await expect(summary).toContainText('600 square feet');
  await info.attach('phone-office-summary', { body: await page.screenshot(), contentType: 'image/png' });
  expect(errors).toEqual([]);
});

test('an edit receipt keeps partial and missing token counts on its own chat message', { tag: '@seeded-workstation' }, async ({ page }) => {
  await page.goto('/');
  await page.getByRole('button', { name: 'Open example office plan' }).click();
  await expect(page.locator('.upload-bar-compact')).toContainText('office-issued.dxf');
  const input = page.getByTestId('chat-textarea');
  const prompt = 'Move the first line east';
  await page.route('**/api/v2/prompt', async route => {
    const response = await route.fetch();
    expect(response.ok()).toBeTruthy();
    const proposal = await response.json();
    expect(proposal.response_type).toBe('plan_only');
    proposal.audit.token_usage = {
      requests: 2, input_tokens: 0, input_reports: 1, output_tokens: null, output_reports: 0,
      cost_upper_bound_usd: '0.012345678901', cost_limit_usd: '0.05',
    };
    await route.fulfill({response, json: proposal});
  }, { times: 1 });
  await input.fill(prompt);
  await input.press('Enter');
  const receipt = '2 model requests · 0 input tokens (1 of 2 requests reported) · output tokens unreported · At most $0.012345678901 of $0.05 USD';
  await expect(page.getByText(receipt)).toBeVisible();
  const next = page.waitForResponse(r => r.url().endsWith('/api/v2/prompt'));
  await input.fill(prompt);
  await input.press('Enter');
  expect((await (await next).json()).audit.token_usage).toBeNull();
  await expect(page.getByText(receipt)).toHaveCount(1);
});
