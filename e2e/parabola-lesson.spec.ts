import { execFileSync } from 'node:child_process';
import { existsSync } from 'node:fs';
import { test, expect } from '@playwright/test';

test('edits and saves the parabola example, reloads it, then downloads a decodable MP4', async ({ page, request }) => {
  const pageErrors: string[] = [];
  page.on('pageerror', (error) => pageErrors.push(error.message));

  await page.goto('/');
  const examplePicker = page.getByLabel('Load example');
  await expect(examplePicker).toBeEnabled();
  await examplePicker.selectOption({ label: 'Algebra · Shift a parabola' });
  await expect(page.getByRole('region', { name: 'Lesson step 1 of 3' })).toBeVisible();

  await page.getByRole('button', { name: 'Select Shift block' }).click();
  await expect(page.getByRole('region', { name: 'Lesson step 1 of 3' })).toContainText('change the Shift block');
  const shiftValue = page.getByLabel('y', { exact: true });
  await expect(shiftValue).toHaveValue('2');
  await shiftValue.fill('3');
  await expect(page.getByRole('region', { name: 'Lesson step 2 of 3' })).toBeVisible();

  await page.getByRole('button', { name: 'Save project' }).click();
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
  await expect(shiftNode).toContainText('3');

  await page.getByRole('button', { name: 'Render scene' }).click();
  const downloadLink = page.getByRole('link', { name: 'Download MP4' });
  await expect(downloadLink).toBeVisible({ timeout: 180_000 });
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

  expect(pageErrors).toEqual([]);
});
