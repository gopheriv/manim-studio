import { randomUUID } from 'node:crypto';
import { expect, test, type ConsoleMessage, type Page } from '@playwright/test';
import type { ProjectDocument } from '../apps/web/src/types';
import { choose, menuButton, openProject } from './catalog-helpers';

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
  await openProject(page, id);
  await choose(page, 'Scene', project.scenes!.find((scene) => scene.id === project.activeSceneId)!.name);
  const curve = page.locator('.react-flow__node[data-id="parabola"]');
  await curve.click();
  const expression = page.getByRole('textbox', { name: /^expression/i });
  await expect(expression).toHaveValue('x^2');
  await expression.fill('x**2 + 1');
  await expression.press('Tab');
  await expect(curve).toContainText('x^2 + 1');
  expect((await request.delete(`/api/projects/${id}`)).status()).toBe(204);

  const staleRequests: string[] = [];
  page.on('request', (entry) => {
    if (new URL(entry.url()).pathname.startsWith(`/api/projects/${id}`)) staleRequests.push(entry.url());
  });
  await page.reload();
  await expect(page.getByText('Recovered Recovery example as an unsaved copy.', { exact: false })).toBeVisible();
  await expect(page.getByLabel('Project name')).toHaveValue('Recovery example');
  await expect(curve).toContainText('x^2 + 1');
  await page.reload();
  await expect(curve).toContainText('x^2 + 1');

  const saved = page.waitForResponse((response) => new URL(response.url()).pathname === '/api/projects'
    && response.request().method() === 'POST');
  await choose(page, 'File', 'Save project');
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
  await openProject(page, id);
  await expect(page.getByLabel('Project name')).toHaveValue(name);
  const controls = ['Project name', 'Undo', 'Redo', 'Render quality', 'Render scene'].map((label) => [label, page.getByLabel(label, { exact: true })] as const);
  const menus = (['File', 'Edit', 'View', 'Open', 'Scene'] as const).map((label) => [label, menuButton(page, label)] as const);
  const layouts = ['Stage', 'Split', 'Graph'].map((label) => [label, page.getByRole('group', { name: 'Layout' }).getByRole('button', { name: label })] as const);
  // 1050 px is the narrowest supported window and 1280 x 720 the default CI viewport; the rest sit on each side of
  // the header's breakpoints (1300, 1500, 1580), where the bar has the least room.
  for (const width of [1050, 1051, 1100, 1280, 1300, 1301, 1366, 1401, 1500, 1501, 1580, 1581, 1920]) {
    await page.setViewportSize({ width, height: 720 });
    for (const [label, control] of [...menus, ...controls, ...layouts]) {
      await expect(control, `${label} at ${width} px`).toBeVisible();
      // Check the centre and both sides so a partly clipped control cannot pass, even if its centre still works.
      const blocked = await control.evaluate((element) => {
        const box = element.getBoundingClientRect();
        const inset = Math.min(2, box.width / 4);
        for (const x of [box.left + box.width / 2, box.left + inset, box.right - inset]) {
          const hit = document.elementFromPoint(x, box.top + box.height / 2);
          if (!hit || !element.contains(hit)) {
            return { x, left: box.left, right: box.right, hit: hit?.getAttribute('aria-label') ?? hit?.tagName ?? 'viewport' };
          }
        }
        return null;
      });
      expect(blocked, `${label} is covered at ${width} px`).toBeNull();
    }
  }
  expect((await request.delete(`/api/projects/${id}`)).status()).toBe(204);
});

test('keeps typing, focus, panel sizes and undo intact with the keyboard alone', async ({ page, request }) => {
  const problems: string[] = [];
  page.on('pageerror', (error) => problems.push(error.message));
  // A half-typed formula may reach the stage when typing is slow. The server refuses it, which is right.
  const unfinished = (message: ConsoleMessage) => /\/api\/graphs\/evaluate/.test(message.location().url) && message.text().includes('422');
  page.on('console', (message) => { if (['error', 'warning'].includes(message.type()) && !unfinished(message)) problems.push(message.text()); });
  const examples = await (await request.get('/api/examples')).json() as ProjectDocument[];
  const parabola = examples.find((example) => example.name === 'Algebra · Shift a parabola')!;
  const id = randomUUID();
  expect((await request.post('/api/projects', { data: { ...parabola, id, name: 'Keyboard example' } })).status()).toBe(201);
  const second = await (await request.post(`/api/projects/${id}/scenes`, { data: { name: 'Second scene' } })).json() as { id: string };
  await page.goto('/');
  await openProject(page, id);
  const project = await (await request.get(`/api/projects/${id}`)).json() as ProjectDocument;
  const first = project.scenes!.find((scene) => scene.id !== second.id)!.name;
  await choose(page, 'Scene', first);

  // The letters and keys that are shortcuts elsewhere are only text in a field.
  const curve = page.locator('.react-flow__node[data-id="parabola"]');
  await curve.click();
  const blocks = await page.locator('.react-flow__node').count();
  const expression = page.getByRole('textbox', { name: /^expression/i });
  await expression.fill('');
  await expression.pressSequentially('k - k + x^2 + 1');
  await expression.press('Home');
  await expression.press('Delete');
  await expect(expression).toHaveValue(' - k + x^2 + 1');
  await expect(page.locator('.react-flow__node')).toHaveCount(blocks);
  await expect(page.getByRole('button', { name: 'Play timeline', exact: true })).toBeVisible();
  await expression.fill('x^2 + 3');
  await expression.press('Tab');
  await expect(curve).toContainText('x^2 + 3');

  // Escape closes a menu and gives the focus back to its button.
  const file = menuButton(page, 'File');
  await file.focus();
  await page.keyboard.press('Enter');
  await expect(page.getByRole('menu', { name: 'File', exact: true })).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.getByRole('menu', { name: 'File', exact: true })).toHaveCount(0);
  await expect(file).toBeFocused();

  // Panels are resized with the arrow keys, within their limits, and keep their size.
  const divider = page.getByRole('separator', { name: 'Resize properties' });
  const width = Number(await divider.getAttribute('aria-valuenow'));
  await divider.focus();
  await page.keyboard.press('ArrowLeft');
  await expect(divider).toHaveAttribute('aria-valuenow', String(width + 8));
  for (let press = 0; press < 12; press++) await page.keyboard.press('Shift+ArrowLeft');
  await expect(divider).toHaveAttribute('aria-valuenow', '360');

  // Another scene and back: undo still belongs to the scene it was made in, or does nothing at all.
  await choose(page, 'Scene', 'Second scene');
  await expect(curve).toHaveCount(0);
  await choose(page, 'Scene', first);
  await expect(curve).toContainText('x^2 + 3');
  await curve.click();
  await expression.fill('x^2 + 4');
  await expression.press('Tab');
  await expect(curve).toContainText('x^2 + 4');
  await page.keyboard.press('Escape');
  await choose(page, 'Edit', 'Undo');
  await expect(curve).toContainText('x^2 + 3');
  await choose(page, 'Edit', 'Redo');
  await expect(curve).toContainText('x^2 + 4');

  // The main controls are reachable with Tab on a narrow and a wide window.
  for (const size of [1050, 1440, 1920]) {
    await page.setViewportSize({ width: size, height: 900 });
    await file.focus();
    const reached = new Set<string>();
    for (let press = 0; press < 40; press++) {
      reached.add(await page.evaluate(() => document.activeElement?.getAttribute('aria-label') ?? document.activeElement?.textContent ?? ''));
      await page.keyboard.press('Tab');
    }
    for (const label of ['File', 'Open', 'Project name', 'Render scene']) expect([...reached], `Tab at ${size} px`).toContain(label);
  }
  expect(problems).toEqual([]);
  expect((await request.delete(`/api/projects/${id}`)).status()).toBe(204);
});

test('opens a panel although the first request for its code is lost', async ({ page }) => {
  let lost = 0;
  await page.route('**/RendererSettingsDialog*', (route) => lost++ ? route.continue() : route.abort());
  await page.goto('/');
  await choose(page, 'File', /^Renderer and GPU settings/);
  await expect(page.getByRole('dialog', { name: /renderer/i })).toBeVisible();
  expect(lost).toBeGreaterThan(1);
});

test('an older window does not overwrite a newer save unless the user says so', async ({ page, context, request }) => {
  const examples = await (await request.get('/api/examples')).json() as ProjectDocument[];
  const id = randomUUID();
  expect((await request.post('/api/projects', { data: { ...examples[0], id, name: 'Open twice' } })).status()).toBe(201);
  const stored = async () => (await (await request.get(`/api/projects/${id}`)).json() as ProjectDocument).name;
  const open = async (window: Page) => {
    await window.goto('/');
    if (await window.getByLabel('Project name').inputValue() !== 'Open twice') await openProject(window, id);
    await expect(window.getByLabel('Project name')).toHaveValue('Open twice');
  };
  const save = async (window: Page, name: string) => {
    await window.getByLabel('Project name').fill(name);
    await window.keyboard.press('Control+s');
  };
  const older = await context.newPage();
  await open(page);
  await open(older);
  await save(page, 'Newer work');
  await expect.poll(stored).toBe('Newer work');
  await save(older, 'Older window');
  const warning = older.getByRole('alert');
  await expect(warning).toContainText('saved in another window. Nothing was overwritten');
  expect(await stored()).toBe('Newer work');
  await expect(older.getByLabel('Project name')).toHaveValue('Older window');
  await warning.getByRole('button', { name: 'Replace it with mine' }).click();
  await expect.poll(stored).toBe('Older window');
  await save(older, 'And on');
  await expect.poll(stored).toBe('And on');
  expect((await request.delete(`/api/projects/${id}`)).status()).toBe(204);
});

test('keeps what is changed while a slow save is still on its way', async ({ page, request }) => {
  const examples = await (await request.get('/api/examples')).json() as ProjectDocument[];
  const circle = examples.find((example) => example.name === 'Geometry · Circle transformation')!;
  const id = randomUUID();
  expect((await request.post('/api/projects', { data: { ...circle, id, name: 'Slow save' } })).status()).toBe(201);
  const stored = async () => await (await request.get(`/api/projects/${id}`)).json() as ProjectDocument;
  await page.goto('/');
  await openProject(page, id);
  await expect(page.getByText('Opened Slow save.')).toBeVisible();
  let arrived = 0;
  await page.route(`**/api/projects/${id}?*`, async (route) => {
    arrived += 1;
    await new Promise((resolve) => setTimeout(resolve, 1500));
    await route.continue();
  });
  const name = page.getByLabel('Project name');
  const radius = page.getByRole('spinbutton', { name: /^Radius/ });
  await page.locator('.react-flow__node[data-id="circle"]').click();
  await name.fill('First');
  await page.keyboard.press('Control+s');
  await expect.poll(() => arrived).toBe(1);
  await radius.fill('2.2');
  await radius.press('Tab');
  await name.fill('Second');
  await expect.poll(async () => (await stored()).name).toBe('First');
  await expect(page.locator('.bar')).toContainText('Unsaved');
  await expect(name).toHaveValue('Second');
  await expect(radius).toHaveValue('2.2');

  // Two saves in a row are stored in order and are no conflict.
  await page.keyboard.press('Control+s');
  await name.fill('Third');
  await page.keyboard.press('Control+s');
  await expect.poll(async () => (await stored()).name, { timeout: 15_000 }).toBe('Third');
  expect((await stored()).graph.nodes.find((node) => node.id === 'circle')!.parameters.radius).toBe(2.2);
  await expect(page.locator('.bar')).not.toContainText('Unsaved');
  await expect(page.getByRole('alert')).toHaveCount(0);
  expect((await request.delete(`/api/projects/${id}`)).status()).toBe(204);
});

test('keeps working with a studio on this computer when the internet connection drops', async ({ page, request }) => {
  const examples = await (await request.get('/api/examples')).json() as ProjectDocument[];
  const circle = examples.find((example) => example.name === 'Geometry · Circle transformation')!;
  const id = randomUUID();
  expect((await request.post('/api/projects', { data: { ...circle, id, name: 'No internet' } })).status()).toBe(201);
  await page.goto('/');
  await openProject(page, id);
  await expect(page.getByText('Opened No internet.')).toBeVisible();
  const check = page.getByRole('region', { name: 'Scene check' });
  await expect(check).toContainText('No problems');
  // What the browser reports when the Wi-Fi goes away. The studio itself can still be reached.
  await page.evaluate(() => window.dispatchEvent(new Event('offline')));
  await page.locator('.react-flow__node[data-id="circle"]').click();
  await page.getByRole('spinbutton', { name: /^Radius/ }).fill('-3');
  await page.keyboard.press('Tab');
  await expect(check).toContainText(/radius/i);
  expect((await request.delete(`/api/projects/${id}`)).status()).toBe(204);
});
