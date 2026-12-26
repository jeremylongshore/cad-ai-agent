import { test, expect } from '@playwright/test';

test('privacy uses first-party assets and a local workspace can analyze the office offline', { tag: '@seeded-workstation' }, async ({ page, baseURL }) => {
  const origin = new URL(baseURL).origin;
  const external = new Set();
  const sdkRequests = [];
  await page.context().route(/^https?:\/\//, route => {
    const url = new URL(route.request().url());
    if (/firebase/i.test(url.pathname)) sdkRequests.push(url.pathname);
    const target = url.origin;
    if (target === origin) return route.continue();
    external.add(target);
    return route.abort();
  });

  // Shared hosts can require a remote identity provider for the workspace.
  // Their public privacy route is still available entirely from the app origin.
  if (process.env.TARGET !== 'production') {
    await page.goto('/');
    await expect(page.getByRole('banner').getByText('Local workstation', { exact: true })).toBeVisible();
    await page.getByRole('button', { name: 'Open example office plan' }).click();
    const prompt = page.getByTestId('chat-textarea');
    await prompt.fill('Summarize this drawing');
    await prompt.press('Enter');
    await expect(page.getByRole('region', { name: 'Drawing summary' })).toContainText('600 square feet');
    const viewer = page.getByTestId('dxf-viewer');
    await expect(viewer.locator('canvas')).toBeVisible();
    await expect(viewer.locator('.dxf-viewer__overlay')).toHaveCount(0, { timeout: 30_000 });
  }

  await page.goto('/privacy');
  await expect(page.getByRole('heading', { name: 'Privacy Policy' })).toBeVisible();
  await expect(page.getByText(/SQLite database in a Docker volume/)).toBeVisible();
  await expect(page.getByText(/Firebase Authentication manages sign-in/)).toBeVisible();
  await expect(page.getByRole('link', { name: 'GitHub', exact: true })).toHaveAttribute('href', 'https://github.com/jeremylongshore/cad-ai-agent');
  const loaded = await page.evaluate(async () => {
    const style = getComputedStyle(document.documentElement);
    const families = ['--font-body', '--font-display'].map(name => style.getPropertyValue(name).trim().split(',')[0]);
    return Promise.all(families.map(async family => {
      const faces = await document.fonts.load('500 16px ' + family, 'Office');
      return faces.some(face => face.status === 'loaded') ? family.replace(/^["']|["']$/g, '') : null;
    }));
  });
  expect(loaded).toEqual(['Inter Variable', 'Space Grotesk Variable']);
  expect([...external]).toEqual([]);
  expect(sdkRequests).toEqual([]);
});
