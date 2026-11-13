import { randomUUID } from 'node:crypto';
import { expect, test } from '@playwright/test';
import type { ProjectDocument } from '../apps/web/src/types';

test('recovers an unavailable saved project as a new copy with all scenes', async ({ page, request }) => {
  const examples = await request.get('/api/examples');
  expect(examples.ok()).toBe(true);
  const parabola = (await examples.json() as ProjectDocument[]).find((example) => example.name === 'Algebra · Shift a parabola')!;
  const id = randomUUID();
  const created = await request.post('/api/projects', { data: { ...parabola, id, name: 'Recovery example' } });
  expect(created.status()).toBe(201);
  const project = await created.json() as ProjectDocument;
  const added = await request.post(`/api/projects/${id}/scenes`, { data: { name: 'Second scene' } });
  expect(added.status()).toBe(201);
  const secondScene = await added.json();

  await page.goto('/');
  await page.getByLabel('Open project').selectOption(id);
  await page.getByLabel('Active scene').selectOption(project.activeSceneId!);
  const curve = page.locator('.react-flow__node[data-id="parabola"]');
  await curve.click();
  const expression = page.getByRole('textbox', { name: /^expression/i });
  await expect(expression).toHaveValue('x**2');
  await expression.fill('x**2 + 1');
  await expression.press('Tab');
  await expect(curve).toContainText('x**2 + 1');
  expect((await request.delete(`/api/projects/${id}`)).status()).toBe(204);

  const staleRequests: string[] = [];
  page.on('request', (entry) => {
    if (new URL(entry.url()).pathname.startsWith(`/api/projects/${id}`)) staleRequests.push(entry.url());
  });
  await page.reload();
  await expect(page.getByText('Recovered Recovery example as an unsaved copy.', { exact: false })).toBeVisible();
  await expect(page.getByLabel('Project name')).toHaveValue('Recovery example');
  await expect(curve).toContainText('x**2 + 1');
  await page.reload();
  await expect(curve).toContainText('x**2 + 1');

  const saved = page.waitForResponse((response) => new URL(response.url()).pathname === '/api/projects'
    && response.request().method() === 'POST');
  await page.getByRole('button', { name: 'Save project' }).click();
  const response = await saved;
  expect(response.status()).toBe(201);
  const copy = await response.json() as ProjectDocument;
  expect(copy.id).not.toBe(id);
  expect(copy.activeSceneId).toBe(project.activeSceneId);
  expect(copy.graph.nodes.find((node) => node.id === 'parabola')?.parameters.expression).toBe('x**2 + 1');
  expect(copy.scenes?.find((scene) => scene.id === secondScene.id)?.name).toBe('Second scene');
  expect(staleRequests).toEqual([]);
  await expect(page.getByText('Project saved locally.', { exact: true })).toBeVisible();
});
