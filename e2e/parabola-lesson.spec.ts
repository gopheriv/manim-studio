import { execFileSync } from 'node:child_process';
import { existsSync } from 'node:fs';
import { test, expect } from '@playwright/test';
import { choose, menuButton, openExample } from './catalog-helpers';

test('shows a new user the way to the first lesson, and not again after hiding it', async ({ page }) => {
  // Other tests may have saved projects on this server; someone new has none.
  await page.route(/\/api\/projects(\?summary=true)?$/, (route) => (route.request().method() === 'GET' ? route.fulfill({ json: [] }) : route.continue()));
  await page.goto('/');
  const welcome = page.getByRole('region', { name: 'Getting started' });
  await welcome.getByRole('button', { name: 'Start the first lesson' }).click();
  await expect(page.getByRole('region', { name: 'Lesson step 1 of 3' })).toBeVisible();
  await expect(welcome).toHaveCount(0);

  await page.evaluate(() => localStorage.clear());
  await page.reload();
  await welcome.getByRole('button', { name: 'Hide getting started' }).click();
  await expect(welcome).toHaveCount(0);
  await page.reload();
  await expect(menuButton(page, 'Open')).toBeEnabled();
  await expect(welcome).toHaveCount(0);
});

test('edits and saves the parabola example, reloads it, then downloads a decodable MP4', async ({ page, request }) => {
  const pageErrors: string[] = [];
  page.on('pageerror', (error) => pageErrors.push(error.message));

  await page.goto('/');
  await expect(menuButton(page, 'Open')).toBeEnabled();
  await openExample(page, 'Algebra · Shift a parabola');
  await expect(page.getByRole('region', { name: 'Lesson step 1 of 3' })).toBeVisible();

  await page.getByRole('button', { name: 'Select Shift block' }).click();
  await expect(page.getByRole('region', { name: 'Lesson step 1 of 3' })).toContainText('In Properties, change Shift y');
  const shiftValue = page.getByLabel('Shift y', { exact: true });
  await expect(shiftValue).toHaveValue('2');
  await shiftValue.fill('3');
  await expect(page.getByRole('region', { name: 'Lesson step 2 of 3' })).toBeVisible();

  await choose(page, 'File', 'Save project');
  await expect(page.getByText('Saved', { exact: true })).toBeVisible();
  const savedProjectName = await page.getByLabel('Project name').inputValue();
  const savedProjectsResponse = await request.get('/api/projects');
  expect(savedProjectsResponse.ok()).toBeTruthy();
  const savedProjects = await savedProjectsResponse.json() as Array<{
    id: string;
    name: string;
    graph: { nodes: Array<{ componentId: string; parameters: Record<string, unknown> }> };
  }>;
  const savedProject = savedProjects.find((project) => project.name === savedProjectName);
  expect(savedProject).toBeDefined();
  expect(savedProject?.graph.nodes.find((node) => node.componentId === 'animation.shift')?.parameters.y).toBe(3);

  await page.reload();
  await expect(page.getByLabel('Project name')).toHaveValue(savedProjectName);
  const shiftNode = page.locator('.react-flow__node').filter({ hasText: /^Shift/ });
  await expect(shiftNode).toHaveCount(1);
  await shiftNode.click();
  await expect(page.getByLabel('Shift y', { exact: true })).toHaveValue('3');

  const submissions: Array<{ key: string; jobId: string }> = [];
  await page.route('**/api/renders', async (route) => {
    const key = route.request().headers()['idempotency-key'];
    expect(key).toMatch(/^[0-9a-f-]{36}$/);
    const queued = await route.fetch();
    expect(queued.status()).toBe(202);
    submissions.push({ key, jobId: (await queued.json()).id });
    // Let the server accept the original render before dropping the browser's response.
    if (submissions.length === 1) await route.abort('connectionreset');
    else await route.fulfill({ response: queued });
  });
  await page.getByRole('button', { name: 'Render scene' }).click();
  const progress = page.getByRole('status', { name: 'Render progress' });
  await expect(progress).toContainText(/Render queued|Preparing render|Rendering scene|Encoding MP4|Verifying MP4/);
  const downloadLink = page.getByRole('link', { name: 'Download MP4' });
  await expect(downloadLink).toBeVisible({ timeout: 180_000 });
  await expect(progress).toBeHidden();
  const [download] = await Promise.all([
    page.waitForEvent('download', { timeout: 30_000 }),
    downloadLink.click(),
  ]);
  expect(download.suggestedFilename()).toMatch(/\.mp4$/i);
  const videoPath = await download.path();
  expect(videoPath).not.toBeNull();
  expect(existsSync(videoPath!)).toBe(true);
  execFileSync('ffmpeg', ['-v', 'error', '-i', videoPath!, '-f', 'null', '-'], {
    stdio: 'pipe',
    timeout: 120_000,
  });
  const manifestLink = page.getByRole('link', { name: 'Manifest', exact: true });
  await expect(manifestLink).toBeVisible();
  const manifestResponse = await request.get((await manifestLink.getAttribute('href'))!);
  expect(manifestResponse.ok()).toBeTruthy();
  const manifest = await manifestResponse.json();
  expect(manifest.schemaVersion).toBe('m2m.artifact.v1');
  expect(manifest.identity.irDigest).toMatch(/^[0-9a-f]{64}$/);
  expect(manifest.verification.decoded).toBe(true);
  expect(manifest.verification.width).toBe(854);
  expect(submissions).toHaveLength(2);
  expect(submissions[1]).toEqual(submissions[0]);
  expect(manifest.jobId).toBe(submissions[0].jobId);
  const history = await request.get(`/api/projects/${savedProject!.id}/renders`);
  expect(history.ok()).toBeTruthy();
  expect(await history.json()).toEqual([expect.objectContaining({ id: manifest.jobId, status: 'succeeded', stage: 'completed', attempt: 1 })]);

  expect(pageErrors).toEqual([]);
});
