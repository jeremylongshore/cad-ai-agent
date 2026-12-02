// @ts-check
export async function signInAtDeployment(page, baseURL) {
  const email = process.env.E2E_TEST_EMAIL;
  const password = process.env.E2E_TEST_PASSWORD;
  if (!email || !password) {
    throw new Error('Set E2E_TEST_EMAIL and E2E_TEST_PASSWORD for the deployment test account.');
  }
  if (new URL(page.url()).origin !== new URL(baseURL).origin) {
    throw new Error('Login page is outside the configured deployment origin.');
  }
  await page.getByPlaceholder('Email', { exact: true }).fill(email);
  await page.locator('input[type=password]').fill(password);
  await page.getByRole('button', { name: 'Sign in with Email', exact: true }).click();
}
