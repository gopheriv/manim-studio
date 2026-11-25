import { expect, test, type Page } from '@playwright/test';
import { execFileSync } from 'node:child_process';
import { randomUUID } from 'node:crypto';

const origin = process.env.MANIM_STUDIO_E2E_HOSTED_URL;
const password = process.env.MANIM_STUDIO_E2E_HOSTED_PASSWORD;
test.skip(!origin || !password, 'Requires an isolated HTTPS staging deployment and two provisioned test accounts.');

async function signIn(page: Page, username: string) {
  await page.goto('/');
  await page.getByLabel('Username').fill(username);
  await page.getByLabel('Password').fill(password!);
  const login = page.waitForResponse((response) => response.url().endsWith('/api/session/login'), { timeout: 60_000 });
  await page.getByRole('button', { name: 'Sign in', exact: true }).click();
  const response = await login;
  expect(response.status()).toBe(200);
  await expect(page.getByRole('button', { name: 'Sign out' })).toBeVisible({ timeout: 60_000 });
}

async function createAndRender(page: Page, name: string, output: string) {
  const picker = page.getByLabel('Load example');
  await expect(picker).toBeEnabled();
  await picker.selectOption({ label: 'Geometry · Circle transformation' });
  const projectName = page.getByLabel('Project name');
  await expect(projectName).toHaveValue('Geometry · Circle transformation (editable copy)');
  await expect(picker).toBeEnabled();
  await projectName.fill(name);
  await expect(projectName).toHaveValue(name);
  const saveResponse = page.waitForResponse((response) =>
    response.request().method() === 'PUT' && /\/api\/projects\/[^/]+$/.test(response.url()), { timeout: 60_000 });
  await page.getByRole('button', { name: 'Save project' }).click();
  const response = await saveResponse;
  expect(response.status()).toBe(200);
  const project = await response.json();
  expect(project.name).toBe(name);
  await expect(page.getByText('Saved', { exact: true })).toBeVisible();
  await page.reload();
  await expect(page.getByLabel('Open project').locator('option').filter({ hasText: name })).toHaveCount(1);
  await page.getByLabel('Open project').selectOption(project.id);
  await expect(page.getByLabel('Project name')).toHaveValue(name);

  if (name.startsWith('Alice')) {
    const frame = page.waitForResponse((response) => response.url().endsWith('/api/graphs/preview-frame'), { timeout: 180_000 });
    await page.getByRole('button', { name: 'Preview frame' }).click();
    const response = await frame;
    expect(response.ok(), response.ok() ? undefined : await response.text()).toBe(true);
  }
  await page.getByRole('button', { name: 'Render scene' }).click();
  const link = page.getByRole('link', { name: 'Download MP4' });
  await expect(link).toBeVisible({ timeout: 180_000 });
  const artifact = (await link.getAttribute('href'))!;
  const [download] = await Promise.all([page.waitForEvent('download'), link.click()]);
  await download.saveAs(output);
  execFileSync('ffmpeg', ['-v', 'error', '-i', output, '-f', 'null', '-'], { timeout: 30_000 });
  const render = artifact.replace(/\/artifacts$/, '');
  const manifest = await page.request.get(`${render}/manifest`);
  expect(manifest.ok()).toBe(true);
  expect((await manifest.json()).verification.decoded).toBe(true);
  return { project, render, artifact };
}

test('each browser account can reopen and export its own work across the hosted stack', async ({ browser }, info) => {
  test.setTimeout(480_000);
  const suffix = randomUUID().slice(0, 8);
  const aliceContext = await browser.newContext({ baseURL: origin, ignoreHTTPSErrors: info.project.use.ignoreHTTPSErrors });
  const bobContext = await browser.newContext({ baseURL: origin, ignoreHTTPSErrors: info.project.use.ignoreHTTPSErrors });
  try {
    const alice = await aliceContext.newPage();
    const bob = await bobContext.newPage();
    await Promise.all([signIn(alice, 'alice'), signIn(bob, 'bob')]);
    const a = await createAndRender(alice, `Alice scene ${suffix}`, info.outputPath('alice.mp4'));
    const b = await createAndRender(bob, `Bob scene ${suffix}`, info.outputPath('bob.mp4'));

    for (const [otherPage, { project, render, artifact }] of [[bob, a], [alice, b]] as const) {
      const projectUrl = `/api/projects/${project.id}`;
      const session = await (await otherPage.request.get('/api/session')).json();
      const headers = { Origin: origin!, 'X-CSRF-Token': session.csrfToken };
      const list = await (await otherPage.request.get('/api/projects')).json();
      expect(list.some((item: { id: string }) => item.id === project.id)).toBe(false);
      for (const url of [projectUrl, `${projectUrl}/scenes/${project.activeSceneId}`, `${projectUrl}/assets`,
        `${projectUrl}/renders`, render, `${render}/logs`, `${render}/manifest`, artifact]) {
        expect((await otherPage.request.get(url)).status(), url).toBe(404);
      }
      expect((await otherPage.request.put(projectUrl, { headers, data: project })).status()).toBe(404);
      expect((await otherPage.request.post(`${render}/cancel`, { headers })).status()).toBe(404);
    }

    await alice.getByRole('button', { name: 'Sign out' }).click();
    await expect(alice.getByRole('heading', { name: 'Sign in to Manim Studio' })).toBeVisible();
    expect((await alice.request.get(a.artifact)).status()).toBe(401);
  } finally {
    await Promise.all([aliceContext.close(), bobContext.close()]);
  }
});
