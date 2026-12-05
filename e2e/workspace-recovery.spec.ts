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

test('keeps every header control clickable with long project and scene names', async ({ page, request }) => {
  const examples = await request.get('/api/examples');
  expect(examples.ok()).toBe(true);
  const parabola = (await examples.json() as ProjectDocument[]).find((example) => example.name === 'Algebra · Shift a parabola')!;
  const id = randomUUID();
  const name = 'Quadratic functions: shifting, stretching and reflecting a parabola';
  expect((await request.post('/api/projects', { data: { ...parabola, id, name } })).status()).toBe(201);
  expect((await request.post(`/api/projects/${id}/scenes`, { data: { name: 'Second scene: vertical stretch by a factor of two' } })).status()).toBe(201);

  await page.goto('/');
  await page.getByLabel('Open project').selectOption(id);
  await expect(page.getByLabel('Project name')).toHaveValue(name);
  const controls = ['New project', 'Create scene', 'Load example', 'Open project', 'Export project', 'Import project', 'Save project',
    'Compile scene', 'Render scene', 'Project name', 'Active scene', 'Rename scene', 'Delete scene', 'Delete project'];
  // 1050 px is the narrowest supported window and 1280 x 720 the default CI viewport; the rest sit on each side of
  // the header's breakpoints (1300, 1500, 1580), where the bar has the least room.
  for (const width of [1050, 1100, 1280, 1301, 1366, 1401, 1501, 1581, 1920]) {
    await page.setViewportSize({ width, height: 720 });
    for (const label of controls) {
      const control = page.getByLabel(label, { exact: true });
      await expect(control, `${label} at ${width} px`).toBeVisible();
      // The element under the control's centre must be the control itself, not a neighbour drawn over it.
      const onTop = await control.evaluate((element) => {
        const box = element.getBoundingClientRect();
        const hit = document.elementFromPoint(box.left + box.width / 2, box.top + box.height / 2);
        return Boolean(hit && (hit === element || element.contains(hit)));
      });
      expect(onTop, `${label} is covered at ${width} px`).toBe(true);
    }
  }
  expect((await request.delete(`/api/projects/${id}`)).status()).toBe(204);
});
