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
