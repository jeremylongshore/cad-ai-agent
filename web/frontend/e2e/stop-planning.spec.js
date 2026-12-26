// Exercise both response orders independently of provider latency.
import { test, expect } from '@playwright/test';

test('retry a failed stop and ignore a delayed proposal after confirmation',
  { tag: '@seeded-workstation' }, async ({ page }) => {
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.goto('/');
    await page.getByRole('button', { name: 'Open example office plan' }).click();
    const prompt = page.getByTestId('chat-textarea');
    await expect(prompt).toBeEnabled();

    let release;
    const gate = new Promise(resolve => { release = resolve; });
    let original;
    await page.route('**/api/v2/prompt', async route => {
      original = route.request().postDataJSON();
      await gate;
      await route.fulfill({ json: {
        response_type: 'plan_only', operations: [{ description: 'Obsolete edit' }],
      } });
    }, { times: 1 });
    const stops = [];
    await page.route('**/api/plan/cancel', async route => {
      stops.push(route.request().postDataJSON());
      if (stops.length === 1) return route.fulfill({ status: 503, json: { detail: 'Offline' } });
      return route.fulfill({ json: { cancelled: true } });
    });

    await prompt.fill('Move the first line east');
    await prompt.press('Enter');
    const stop = page.getByRole('button', { name: 'Stop planning' });
    await expect.poll(() => original?.planning_id).toBeTruthy();
    await stop.click();
    await expect(page.getByText(/Could not confirm the stop/)).toBeVisible();
    await expect(prompt).toBeDisabled();
    await stop.click();
    const key = { session_id: original.session_id, planning_id: original.planning_id };
    expect(stops).toEqual([key, key]);
    await expect(page.getByText(/Planning stopped/)).toHaveCount(1);
    await expect(page.getByRole('button', { name: 'Download edited DXF' })).toHaveCount(0);
    await expect(prompt).toBeEnabled();
    await prompt.fill('Summarize this drawing');
    await prompt.press('Enter');
    const summary = page.getByRole('region', { name: 'Drawing summary' });
    await expect(summary).toContainText('600 square feet');
    const late = page.waitForResponse(res => res.url().endsWith('/api/v2/prompt'));
    release();
    await (await late).finished();
    await expect(page.getByText('Obsolete edit', { exact: false })).toHaveCount(0);
    await expect(page.getByRole('button', { name: 'Review Selected' })).toHaveCount(0);
    await expect(summary).toBeVisible();
    await expect(stop).toHaveCount(0);
    expect(errors).toEqual([]);
  });
