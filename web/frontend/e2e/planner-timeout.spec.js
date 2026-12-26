import { test, expect } from '@playwright/test';
import { fileURLToPath } from 'node:url';
import { createServer } from 'vite';

let clientServer;
test.beforeAll(async () => {
  clientServer = await createServer({
    root: fileURLToPath(new URL('..', import.meta.url)),
    configFile: false,
    envFile: false,
    define: { 'import.meta.env.VITE_DEV_AUTH': '"1"' },
    server: { host: '127.0.0.1', port: 0, hmr: false },
    logLevel: 'error',
  });
  await clientServer.listen();
});
test.afterAll(async () => clientServer?.close());

test('both planning clients wait past the ordinary request deadline', async ({ page }) => {
  await page.route('**/test-planner.html', route => route.fulfill({
    contentType: 'text/html', body: '<title>Planner request test</title>',
  }));
  await page.goto(new URL('test-planner.html', clientServer.resolvedUrls.local[0]).href);
  await page.clock.install();
  await page.evaluate(async () => {
    const { planEdit, v2Prompt, clearHistory } = await import('/src/lib/api.js');
    window.pendingRequests = [];
    window.fetch = (_url, { signal }) => new Promise((resolve, reject) => {
      signal.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')));
      window.pendingRequests.push(() => resolve(Response.json({ completed: true })));
    });
    window.results = Promise.allSettled([
      planEdit('test', 'move'), v2Prompt('test', 'move'), clearHistory('test'),
    ]);
  });
  await page.clock.fastForward(61_000);
  const results = await page.evaluate(() => {
    window.pendingRequests.forEach(complete => complete());
    return window.results.then(items => items.map(item =>
      item.status === 'fulfilled' ? item.value.completed : item.reason.message));
  });
  expect(results).toEqual([true, true, expect.stringContaining('timed out')]);
});
