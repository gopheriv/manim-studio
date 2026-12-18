/**
 * User stories from docs/qa/feature_tracker.csv that no other spec covers. Each test names the stories it checks.
 * Checks are soft so one run reports every story behaviour that fails, not only the first.
 */
import { readFileSync } from 'node:fs';
import { expect, test, type Page } from '@playwright/test';
import { connect, node } from './catalog-helpers';

const toast = (page: Page) => page.locator('.toast');
const saveState = (page: Page) => page.locator('.save-state');
const nodes = (page: Page) => page.locator('.react-flow__node');
const dockTab = (page: Page, name: string) => page.locator('.dock-tab', { hasText: name });

async function freshStarter(page: Page, name?: string) {
  await page.goto('/');
  await page.getByRole('button', { name: 'New project' }).click();
  await expect(page.getByLabel('Project name')).toHaveValue('Untitled Scene');
  await expect(nodes(page)).toHaveCount(3);
  if (name) await page.getByLabel('Project name').fill(name);
}

async function saveProject(page: Page) {
  await page.getByRole('button', { name: 'Save project' }).click();
  await expect(toast(page)).toContainText('Project saved');
  await expect(saveState(page)).toHaveText('Saved');
}

async function addFromLibrary(page: Page, search: string, name: string) {
  await page.getByPlaceholder('Find a block or lesson…').fill(search);
  await page.locator('.library-item').filter({ has: page.locator('strong', { hasText: new RegExp(`^${name}$`) }) }).first().click();
  await page.getByPlaceholder('Find a block or lesson…').fill('');
}

const unique = (label: string) => `${label} ${Date.now().toString(36)}`;

/** Click the canvas where no block, control or minimap is drawn. */
async function clickEmptyCanvas(page: Page) {
  const point = await page.locator('.react-flow__pane').evaluate((pane) => {
    const box = pane.getBoundingClientRect();
    for (let y = box.top + 20; y < box.bottom - 20; y += 20) {
      for (let x = box.left + 60; x < box.right - 20; x += 20) {
        if (document.elementFromPoint(x, y) === pane) return { x, y };
      }
    }
    return null;
  });
  if (!point) throw new Error('No empty canvas point');
  await page.mouse.click(point.x, point.y);
}

test('F01 F05 F06 F02 F07 F08 F09 F15: starter, rename, save, reload, new, open, recover and delete', async ({ page }) => {
  // F01: an empty library opens the starter scene as an unsaved draft.
  await page.route('**/api/projects?summary=true', (route) => route.request().method() === 'GET' ? route.fulfill({ json: [] }) : route.continue());
  await page.goto('/');
  await expect.soft(page.getByLabel('Project name')).toHaveValue('Circle transformation');
  await expect.soft(saveState(page)).toHaveText('Not saved');
  await expect.soft(nodes(page)).toHaveCount(3);
  await dockTab(page, 'Timeline').click();
  await expect.soft(page.getByLabel(/ start$/)).toHaveCount(2);
  await page.unroute('**/api/projects?summary=true');

  // F05, F06: name it and save with Ctrl+S while typing in the name field.
  const name = unique('Story project');
  await page.getByLabel('Project name').fill(name);
  await page.getByLabel('Project name').press('Control+s');
  await expect.soft(toast(page)).toContainText('Project saved locally.');
  await expect.soft(saveState(page)).toHaveText('Saved');
  await page.getByLabel('Project name').fill(`${name} v2`);
  await expect.soft(saveState(page)).toHaveText('Unsaved');

  // F02: reload keeps the unsaved rename.
  await page.reload();
  await expect.soft(page.getByLabel('Project name')).toHaveValue(`${name} v2`);
  await expect.soft(saveState(page)).toHaveText('Unsaved');
  await saveProject(page);

  // F07: New opens an unsaved starter.
  await page.getByRole('button', { name: 'New project' }).click();
  await expect.soft(page.getByLabel('Project name')).toHaveValue('Untitled Scene');
  await expect.soft(saveState(page)).toHaveText('Not saved');
  await page.getByLabel('Project name').fill(unique('Draft only'));

  // F08: open the saved project from the list.
  await page.getByLabel('Open project').selectOption({ label: `${name} v2` });
  await expect.soft(toast(page)).toHaveText(`Opened ${name} v2.`);
  await expect.soft(page.getByLabel('Project name')).toHaveValue(`${name} v2`);

  // F09: the unsaved draft is offered for recovery and restores.
  const recover = page.getByLabel('Open project').locator('option', { hasText: /^Recover: Draft only/ });
  await expect.soft(recover).toHaveCount(1);
  if (await recover.count()) {
    await page.getByLabel('Open project').selectOption({ label: (await recover.first().textContent())! });
    await expect.soft(page.getByLabel('Project name')).toHaveValue(/^Draft only/);
    await page.getByLabel('Open project').selectOption({ label: `${name} v2` });
  }

  // F15: deleting asks first; dismissing keeps the project, accepting removes it.
  page.once('dialog', (dialog) => void dialog.dismiss());
  await page.getByRole('button', { name: 'Delete project' }).click();
  await expect.soft(page.getByLabel('Project name')).toHaveValue(`${name} v2`);
  page.once('dialog', (dialog) => void dialog.accept());
  await page.getByRole('button', { name: 'Delete project' }).click();
  await expect.soft(toast(page)).toHaveText(`Deleted ${name} v2.`);
  await expect.soft(page.getByLabel('Project name')).toHaveValue('Untitled Scene');
  await expect.soft(page.getByLabel('Open project').locator('option', { hasText: `${name} v2` })).toHaveCount(0);
});

test('F08 F10: an opened example is framed on the canvas', async ({ page }) => {
  await freshStarter(page);
  await page.getByLabel('Load example').selectOption({ label: 'Physics · Add two forces' });
  await expect(toast(page)).toContainText('Opened an editable copy');
  await expect(page.locator('.react-flow__node[data-id="force_b"]')).toBeVisible();
  // Every block lies inside the visible canvas, not behind the library, inspector or minimap.
  await expect.poll(async () => page.evaluate(() => {
    const pane = document.querySelector('.react-flow__pane')!.getBoundingClientRect();
    const minimap = document.querySelector('.react-flow__minimap')?.getBoundingClientRect();
    return Array.from(document.querySelectorAll('.react-flow__node')).filter((element) => {
      const box = element.getBoundingClientRect();
      const inside = box.left >= pane.left && box.right <= pane.right && box.top >= pane.top && box.bottom <= pane.bottom;
      const underMinimap = minimap && box.right > minimap.left && box.bottom > minimap.top;
      return !inside || underMinimap;
    }).map((element) => element.getAttribute('data-id'));
  }), { timeout: 10_000 }).toEqual([]);
  await page.locator('.react-flow__node[data-id="force_b"]').click();
  await expect.soft(page.locator('.selected-badge')).toBeVisible();
});

test('F107: opening an example disables every control that changes the current project until the copy opens', async ({ page }) => {
  await freshStarter(page, unique('Before example'));
  await saveProject(page);
  // Hold the copy's creation so the opening state can be inspected.
  let release!: () => void;
  const held = new Promise<void>((resolve) => { release = resolve; });
  await page.route('**/api/projects', async (route) => {
    if (route.request().method() !== 'POST') return route.fallback();
    await held;
    return route.fallback();
  });
  await page.getByLabel('Load example').selectOption({ label: 'Physics · Add two forces' });
  await expect(page.getByRole('status').filter({ hasText: 'Opening example…' })).toBeVisible();
  for (const name of ['New project', 'Create scene', 'Save project', 'Compile scene', 'Render scene', 'Import project', 'Delete project']) {
    await expect.soft(page.getByRole('button', { name, exact: true }), `${name} while an example opens`).toBeDisabled();
  }
  for (const label of ['Load example', 'Open project']) {
    await expect.soft(page.getByLabel(label), `${label} while an example opens`).toBeDisabled();
  }
  await expect.soft(page.getByLabel('Project name'), 'project name while an example opens').not.toBeEditable();
  const scenes = page.getByLabel('Active scene');
  if (await scenes.count()) await expect.soft(scenes, 'scene list while an example opens').toBeDisabled();
  // Keyboard shortcuts do not save or compile the project that is being replaced.
  const sideEffects: string[] = [];
  const recordSideEffect = (request: { method(): string; url(): string }) => {
    if (request.method() === 'PUT' || request.url().includes('/api/graphs/compile')) sideEffects.push(`${request.method()} ${new URL(request.url()).pathname}`);
  };
  page.on('request', recordSideEffect);
  await page.keyboard.press('Control+s');
  await page.keyboard.press('Control+Enter');
  await page.waitForTimeout(500);
  page.off('request', recordSideEffect);
  expect.soft(sideEffects, 'shortcuts while an example opens').toEqual([]);
  release();
  await expect(toast(page)).toHaveText('Opened an editable copy of Physics · Add two forces.');
  await expect.soft(page.getByLabel('Project name')).toBeEditable();
  await expect.soft(page.getByLabel('Project name')).toHaveValue('Physics · Add two forces (editable copy)');
  await page.unroute('**/api/projects');

  // A copy that was created but could not be opened stays reachable from Open.
  await page.route('**/api/projects', (route) => route.request().method() === 'POST'
    ? route.fulfill({ status: 201, contentType: 'application/json', body: JSON.stringify({ id: crypto.randomUUID() }) })
    : route.fallback());
  await page.getByLabel('Load example').selectOption({ label: 'Algebra · Shift a parabola' });
  await expect.soft(toast(page)).toContainText('Created an editable copy of Algebra · Shift a parabola but could not open it:');
  await expect.soft(toast(page)).toContainText('Open it from the Open menu.');
  await expect.soft(page.getByLabel('Load example')).toBeEnabled();
  // The editor still shows the copy that did open, and an edit to it survives a reload there.
  await page.unroute('**/api/projects');
  await page.getByLabel('Project name').fill('Forces after a failed open');
  await page.waitForTimeout(500);
  await page.reload();
  await expect.soft(page.getByLabel('Project name')).toHaveValue('Forces after a failed open');
  await expect.soft(page.locator('.react-flow__node[data-id="force_b"]')).toBeVisible();
});

test('F03 F04: API offline screen with Retry, and engine status', async ({ page, request }) => {
  let failing = true;
  await page.route('**/api/components', (route) => failing ? route.fulfill({ status: 503, body: 'down' }) : route.continue());
  await page.goto('/');
  await expect.soft(page.getByRole('alert')).toContainText('API connection failed. Start the FastAPI service, then retry.', { timeout: 30_000 });
  failing = false;
  await page.getByRole('button', { name: 'Retry' }).click();
  await expect.soft(page.getByLabel('Project name')).toBeVisible({ timeout: 30_000 });

  const health = await (await request.get('/api/health')).json() as { manimCE?: string; ffmpeg?: boolean; latex?: boolean };
  await expect.soft(page.locator('.engine-status')).toHaveText(health.manimCE ? 'ManimCE ready' : 'Manim unavailable');
  const footer = page.locator('.app-footer');
  await expect.soft(footer).toContainText(health.manimCE ? `ManimCE ${health.manimCE}` : 'ManimCE offline');
  await expect.soft(footer).toContainText(health.ffmpeg ? 'FFmpeg ready' : 'FFmpeg missing');
  await expect.soft(footer).toContainText(health.latex ? 'LaTeX ready' : 'LaTeX missing');
  await expect.soft(footer, 'a local editor says the work stays on this computer').toContainText('LOCAL WORKSPACE');
});

test('F11 F12: export a project and import it back; reject unsupported files clearly', async ({ page }, testInfo) => {
  await freshStarter(page, 'Export story');
  const [download] = await Promise.all([page.waitForEvent('download'), page.getByRole('button', { name: 'Export project' }).click()]);
  expect.soft(download.suggestedFilename()).toBe('export-story.json');
  const file = testInfo.outputPath('export-story.json');
  await download.saveAs(file);
  const portable = JSON.parse(readFileSync(file, 'utf8'));
  expect.soft(portable.format).toBe('manim-studio-project');
  expect.soft(portable.formatVersion).toBe(1);
  expect.soft(portable.project.graph.nodes).toHaveLength(3);
  await expect.soft(toast(page)).toHaveText('Exported the project with 0 embedded assets.');

  await page.getByRole('button', { name: 'New project' }).click();
  const input = page.locator('input[type="file"][accept*="json"]');
  await input.setInputFiles(file);
  await expect.soft(toast(page)).toHaveText('Project imported. Save it to add it to your library.');
  await expect.soft(page.getByLabel('Project name')).toHaveValue('Export story');
  await expect.soft(saveState(page)).toHaveText('Not saved');

  await input.setInputFiles({ name: 'notes.json', mimeType: 'application/json', buffer: Buffer.from('this is not json') });
  await expect.soft(toast(page)).toHaveText(/not a valid project file|not valid JSON/i);
  await input.setInputFiles({ name: 'other.json', mimeType: 'application/json', buffer: Buffer.from('{"hello": 1}') });
  await expect.soft(toast(page)).toHaveText('This file is not a supported Manim Studio 1.0.0 project.');
});

test('F13 F14 F106: create, switch, rename and delete scenes', async ({ page }) => {
  const name = unique('Scenes story');
  await freshStarter(page, name);
  await page.getByRole('button', { name: 'Create scene', exact: true }).click();
  await expect.soft(toast(page)).toHaveText(`Created a scene in ${name}.`);
  const sceneSelect = page.getByLabel('Active scene');
  await expect.soft(sceneSelect.locator('option')).toHaveCount(2);
  const options = await sceneSelect.locator('option').allTextContents();
  await sceneSelect.selectOption({ label: options[1] });
  await expect.soft(toast(page)).toHaveText('Scene switched. Save the project to persist the selection.');
  await sceneSelect.selectOption({ label: options[0] });
  await expect.soft(nodes(page)).toHaveCount(3);

  // F106: rename the active scene, delete one, and the last scene cannot be deleted.
  await expect.soft(page.getByRole('button', { name: 'Rename scene' })).toBeVisible();
  await expect.soft(page.getByRole('button', { name: 'Delete scene' })).toBeVisible();
  page.once('dialog', (prompt) => void prompt.accept('Opening'));
  await page.getByRole('button', { name: 'Rename scene' }).click();
  await expect.soft(toast(page)).toHaveText('Renamed the scene to Opening.');
  await expect.soft(sceneSelect.locator('option', { hasText: 'Opening' })).toHaveCount(1);
  page.once('dialog', (confirm) => void confirm.accept());
  await page.getByRole('button', { name: 'Delete scene' }).click();
  await expect.soft(toast(page)).toHaveText('Deleted the scene Opening.');
  await expect.soft(sceneSelect.locator('option')).toHaveCount(1);
  await expect.soft(page.getByRole('button', { name: 'Delete scene' })).toBeDisabled();
  const saved = await (await page.request.get('/api/projects')).json() as Array<{ name: string; scenes: Array<{ name: string }> }>;
  expect.soft(saved.find((project) => project.name === name)?.scenes.map((scene) => scene.name)).toEqual([options[1]]);
});

test('F16 F17 F18 F19 F20 F24 F34 F96: library filters, search, add, drag, hints and help', async ({ page }) => {
  await freshStarter(page);
  // F16
  const categories = page.getByRole('tablist', { name: 'Component categories' });
  await categories.getByRole('tab', { name: 'Geometry' }).click();
  const subcategories = page.getByRole('tablist', { name: 'Component subcategories' });
  await expect.soft(subcategories.getByRole('tab', { name: 'All' })).toHaveAttribute('aria-selected', 'true');
  const firstSub = subcategories.getByRole('tab').nth(1);
  const subName = (await firstSub.textContent())!;
  await firstSub.click();
  await expect.soft(page.locator('.library-item').first()).toBeVisible();
  await categories.getByRole('tab', { name: 'All' }).click();
  await expect.soft(subcategories.getByRole('tab', { name: 'All' })).toHaveAttribute('aria-selected', 'true');
  expect.soft(subName).not.toBe('All');

  // F17: search, empty result, '/' focuses, Escape clears.
  const search = page.getByPlaceholder('Find a block or lesson…');
  await search.fill('zzzz-nothing');
  await expect.soft(page.locator('.empty-list')).toHaveText('No components match “zzzz-nothing”.');
  await clickEmptyCanvas(page);
  await page.keyboard.press('/');
  await expect.soft(search).toBeFocused();
  await page.keyboard.press('Escape');
  await expect.soft(search).toHaveValue('');
  await expect.soft(search).not.toBeFocused();

  // F18: click adds a selected node; F20: required inputs are named.
  await search.fill('square');
  const square = page.locator('.library-item').filter({ has: page.locator('strong', { hasText: /^Square$/ }) }).first();
  await square.click();
  await expect.soft(nodes(page)).toHaveCount(4);
  await expect.soft(page.locator('.selected-badge')).toBeVisible();
  await search.fill('fade in');
  await expect.soft(page.locator('.library-item').filter({ has: page.locator('strong', { hasText: /^Fade In$/ }) }).first()).toContainText(/Needs/);

  // F19: drag onto the canvas.
  await search.fill('triangle');
  const triangle = page.locator('.library-item').filter({ has: page.locator('strong', { hasText: /^Triangle$/ }) }).first();
  await triangle.dragTo(page.locator('.react-flow__pane'), { targetPosition: { x: 200, y: 300 } });
  await expect.soft(nodes(page)).toHaveCount(5);
  await search.fill('');

  // F24, F34
  const count = (await (await page.request.get('/api/components')).json() as unknown[]).length;
  await expect.soft(page.locator('.library-footer')).toContainText(`${count} registered blocks`);
  await expect.soft(page.locator('.hint-chip').nth(0)).toHaveText(/SPACE\s*pan/);
  await expect.soft(page.locator('.hint-chip').nth(1)).toHaveText(/Ctrl\s*\+\s*↵\s*compile/);

  // F96: the help button explains how to build a scene.
  await page.getByRole('button', { name: 'Component help' }).click();
  const help = page.getByRole('note', { name: 'How to build a scene' });
  await expect.soft(help).toBeVisible({ timeout: 3_000 });
  await expect.soft(help).toContainText(/drag it onto the canvas/);
  await expect.soft(help).toContainText(/Timeline/);
  await page.getByRole('button', { name: 'Component help' }).click();
  await expect.soft(help).toBeHidden();
});

test('F21 F22 F23: save, insert and delete a reusable graph', async ({ page }) => {
  await freshStarter(page);
  await page.getByRole('button', { name: 'Save graph as reusable component' }).click();
  const dialog = page.getByRole('dialog', { name: 'Save graph to your library' });
  await expect.soft(dialog).toBeVisible();
  await page.keyboard.press('Escape');
  await expect.soft(dialog).toBeHidden();
  await page.getByRole('button', { name: 'Save graph as reusable component' }).click();
  const name = unique('Reusable circle');
  await dialog.getByLabel('Name').fill(name);
  await dialog.getByRole('button', { name: 'Save graph' }).click();
  await expect.soft(toast(page)).toHaveText(`Saved “${name}” as a reusable graph. It is now included in component retrieval.`);
  const row = page.locator('.saved-graph-row').filter({ hasText: name });
  await expect.soft(row).toHaveCount(1);

  await row.locator('.saved-graph-insert').click();
  await expect.soft(toast(page)).toHaveText(`Inserted “${name}” into the current scene.`);
  await expect.soft(nodes(page)).toHaveCount(6);

  page.once('dialog', (confirm) => void confirm.accept());
  await page.getByRole('button', { name: `Delete ${name}` }).click();
  await expect.soft(toast(page)).toHaveText(`Deleted “${name}” from your saved components.`);
  await expect.soft(row).toHaveCount(0);
});

test('F25: resize panels with the keyboard; sizes persist', async ({ page }) => {
  await freshStarter(page);
  const library = page.getByRole('separator', { name: 'Resize component library' });
  const start = Number(await library.getAttribute('aria-valuenow'));
  await library.focus();
  await page.keyboard.press('ArrowLeft');
  await expect.soft(library).toHaveAttribute('aria-valuenow', String(Math.max(180, start - 8)));
  await page.keyboard.press('Shift+ArrowLeft');
  const after = Number(await library.getAttribute('aria-valuenow'));
  for (let index = 0; index < 20; index += 1) await page.keyboard.press('Shift+ArrowRight');
  await expect.soft(library).toHaveAttribute('aria-valuenow', '300');
  await page.reload();
  await expect.soft(page.getByRole('separator', { name: 'Resize component library' })).toHaveAttribute('aria-valuenow', '300');
  expect.soft(after).toBeLessThan(start);
});

test('F26 F27 F28 F29 F30 F31 F32 F33: wire, refuse, delete, select, undo, copy and empty canvas', async ({ page }) => {
  await freshStarter(page);
  const counts = page.locator('.canvas-location small');
  await expect.soft(counts).toHaveText(/3 nodes\s*·\s*2 connections/);

  // F26: connect the circle to a new Fade Out.
  await addFromLibrary(page, 'fade out', 'Fade Out');
  const fade = node(page, 'Fade Out');
  await connect(page, node(page, 'Circle').locator('.react-flow__handle.source').first(), fade.locator('.react-flow__handle.target').first());
  await expect.soft(counts).toHaveText(/4 nodes\s*·\s*3 connections/);
  // F27: a second wire into the same single input is refused.
  await addFromLibrary(page, 'square', 'Square');
  await connect(page, node(page, 'Square').locator('.react-flow__handle.source').first(), fade.locator('.react-flow__handle.target').first());
  await expect.soft(counts).toHaveText(/5 nodes\s*·\s*3 connections/);

  // F29: select and clear.
  await node(page, 'Square').click();
  await expect.soft(page.locator('.selected-badge')).toBeVisible();
  await page.getByRole('button', { name: 'Clear selection' }).click();
  await expect.soft(page.getByText('Nothing selected')).toBeVisible();
  await node(page, 'Square').click();
  await clickEmptyCanvas(page);
  await expect.soft(page.getByText('Nothing selected')).toBeVisible();

  // F28 + F30: delete with its wires and events, undo, redo.
  await node(page, 'Circle').click();
  await page.keyboard.press('Delete');
  await expect.soft(counts).toHaveText(/4 nodes\s*·\s*0 connections/);
  await page.getByRole('button', { name: 'Undo' }).click();
  await expect.soft(counts).toHaveText(/5 nodes\s*·\s*3 connections/);
  await page.keyboard.press('Control+Shift+z');
  await expect.soft(counts).toHaveText(/4 nodes\s*·\s*0 connections/);
  await page.keyboard.press('Control+z');
  await expect.soft(counts).toHaveText(/5 nodes\s*·\s*3 connections/);
  await page.keyboard.press('Control+y');
  await expect.soft(counts).toHaveText(/4 nodes\s*·\s*0 connections/);
  await page.keyboard.press('Control+z');

  // F31: copy, paste, duplicate.
  await node(page, 'Square').click();
  await page.keyboard.press('Control+c');
  await expect.soft(page.getByRole('button', { name: 'Paste nodes' })).toBeEnabled();
  await page.keyboard.press('Control+v');
  await expect.soft(nodes(page)).toHaveCount(6);
  await page.keyboard.press('Control+d');
  await expect.soft(nodes(page)).toHaveCount(7);

  // F32 (E25): the Fit view button keeps every block clear of the minimap, and an empty canvas invites the first block.
  const blocksUnderMinimap = () => page.evaluate(() => {
    const minimap = document.querySelector('.react-flow__minimap')!.getBoundingClientRect();
    return Array.from(document.querySelectorAll('.react-flow__node'), (block) => block.getBoundingClientRect())
      .filter((box) => box.left < minimap.right && box.right > minimap.left && box.top < minimap.bottom && box.bottom > minimap.top)
      .length;
  });
  for (let guard = 0; guard < 12 && await nodes(page).count(); guard += 1) {
    await page.locator('.react-flow__controls-fitview').click();
    await expect.configure({ soft: true }).poll(blocksUnderMinimap, { message: 'after Fit view no block sits under the minimap' }).toBe(0);
    // Pasted copies cascade 36 units over the block they copy, so click the title strip, which stays visible.
    const first = nodes(page).first();
    const clicked = await first.locator('.node-title').click({ timeout: 5_000 }).then(() => true, () => false);
    expect.soft(clicked, 'after Fit view every block can be clicked').toBe(true);
    if (!clicked) await first.dispatchEvent('click');
    await page.keyboard.press('Delete');
  }
  await expect.soft(page.getByText('Start with a component')).toBeVisible();
  await expect.soft(page.locator('.react-flow__minimap')).toBeVisible();
});

test('F35 F37 F38 F39: edit parameters, see ports, add to timeline, explain needs a model', async ({ page }) => {
  await freshStarter(page);
  await node(page, 'Circle').click();
  const radius = page.getByRole('spinbutton', { name: /^radius/i }).first();
  await radius.fill('2.5');
  await radius.press('Tab');
  await expect.soft(node(page, 'Circle')).toContainText('2.5');
  await expect.soft(saveState(page)).toHaveText('Not saved');
  // F37
  await expect.soft(page.locator('.properties-panel')).toContainText(/OUT/);
  // F38: a new animation is scheduled at the end; once its event is removed, Add to timeline puts it back.
  await addFromLibrary(page, 'fade in', 'Fade In');
  await expect.soft(page.locator('.timeline-event-brief')).toHaveText(/Timeline · starts 2\.7s · 1\.0s/);
  await dockTab(page, 'Timeline').click();
  await page.locator('.timeline-rows > *').filter({ hasText: 'Fade In' }).getByTitle('Remove event').click();
  await node(page, 'Fade In').click();
  await page.getByRole('button', { name: 'Add to timeline' }).click();
  await expect.soft(page.locator('.timeline-event-brief')).toHaveText(/Timeline · starts 2\.7s · 1\.0s/);
  // F39: without a model the explanation is unavailable.
  await node(page, 'Circle').click();
  await expect.soft(page.getByText('LLM unavailable')).toBeVisible();
});

test('F41 F42 F43 F44: timeline events, limits, removal, playhead, zoom and reset', async ({ page }) => {
  await freshStarter(page);
  await dockTab(page, 'Timeline').click();
  await addFromLibrary(page, 'fade out', 'Fade Out');
  // F41: a new animation is scheduled at the end; after removing it, the row offers to add it again.
  await expect.soft(page.getByLabel('Fade Out start')).toHaveValue('2.7');
  await page.locator('.timeline-rows > *').filter({ hasText: 'Fade Out' }).getByTitle('Remove event').click();
  await page.locator('.add-event-inline').first().click();
  await expect.soft(page.getByLabel('Fade Out start')).toHaveValue('2.7');
  await expect.soft(page.getByLabel('Fade Out duration')).toHaveValue('1');
  await page.getByLabel('Fade Out start').fill('-3');
  await expect.soft(page.getByLabel('Fade Out start')).toHaveValue('0');
  await page.getByLabel('Fade Out duration').fill('0');
  await expect.soft(page.getByLabel('Fade Out duration')).toHaveValue('0.1');
  const easing = await page.getByLabel('Fade Out easing').locator('option').allTextContents();
  expect.soft(easing.join(',')).toMatch(/Linear.*Smooth/);
  await page.locator('.timeline-rows > *').filter({ hasText: 'Fade Out' }).getByTitle('Remove event').click();
  await expect.soft(page.getByLabel('Fade Out start')).toHaveCount(0);
  await expect.soft(page.locator('.add-event-inline')).toHaveCount(1);
  // F43: clear the timeline, then undo.
  await page.getByTitle('Clear timeline').click();
  await expect.soft(page.getByLabel(/ start$/)).toHaveCount(0);
  await page.getByRole('button', { name: 'Undo' }).click();
  await expect.soft(page.getByLabel(/ start$/)).toHaveCount(2);
  // F44
  const playhead = page.getByLabel('Timeline playhead');
  await playhead.press('End');
  // The ruler is never shorter than 4 s.
  await expect.soft(playhead).toHaveValue('4');
  await page.getByLabel('Timeline zoom').fill('2');
  await page.getByRole('button', { name: 'RESET' }).click();
  await expect.soft(playhead).toHaveValue('0');
});

test('F45: projectile motion only offers linear easing', async ({ page }) => {
  await page.goto('/');
  await page.getByLabel('Load example').selectOption({ label: 'Physics · Projectile motion' });
  await expect(toast(page)).toContainText('Opened an editable copy');
  await dockTab(page, 'Timeline').click();
  const easing = page.getByLabel(/Move Along Path easing/);
  await expect.soft(easing).toHaveCount(1);
  if (await easing.count()) {
    const enabled = await easing.locator('option:not([disabled])').allTextContents();
    expect.soft(enabled).toEqual(['Linear']);
    await expect.soft(easing).toHaveAttribute('title', /linear easing/i);
  }
});

test('F47 F48 F49 F50 F51: compile, issues, source line, export and stale code', async ({ page }) => {
  await freshStarter(page, 'Compile story');
  await clickEmptyCanvas(page);
  await page.keyboard.press('Control+Enter');
  await expect.soft(toast(page)).toHaveText('Graph validated and compiled to ManimCE Python.');
  await expect.soft(dockTab(page, 'Code')).toHaveClass(/active/);
  await expect.soft(page.locator('.code-panel')).toContainText('GENERATED PYTHON');
  await node(page, 'Circle').click();
  await expect.soft(page.locator('.code-gutter')).toContainText(/Selected block · line \d+/);
  const source = page.getByRole('region', { name: 'Generated ManimCE Python source' });
  const selected = source.locator('[aria-current="location"] code');
  const selectedText = await selected.evaluate((line) => {
    const region = line.closest<HTMLElement>('[role="region"]')!;
    region.focus();
    const selection = window.getSelection()!;
    selection.selectAllChildren(line);
    region.addEventListener('copy', (event) => {
      event.preventDefault(); // Observe native Ctrl+C without overwriting the OS clipboard.
      region.dataset.e2eSourceCopy = selection.toString();
    }, { once: true });
    return line.textContent!;
  });
  await page.keyboard.press('Control+c');
  await expect(source).toHaveAttribute('data-e2e-source-copy', selectedText);
  // Editing and transport keys while reading source must not act on the canvas.
  await source.dispatchEvent('keydown', { key: 'd', ctrlKey: true, bubbles: true });
  await expect(nodes(page)).toHaveCount(3);
  const [download] = await Promise.all([page.waitForEvent('download'), page.getByRole('button', { name: 'Export Python' }).click()]);
  expect.soft(download.suggestedFilename()).toBe('compile-story.py');
  // F51
  const radius = page.getByRole('spinbutton', { name: /^radius/i }).first();
  await radius.fill('2');
  await radius.press('Tab');
  await expect.soft(page.getByText('STALE CODE')).toBeVisible();
  await page.getByRole('button', { name: 'Refresh code' }).click();
  await expect.soft(page.getByText('STALE CODE')).toHaveCount(0);
  // F48: a broken graph lists issues that focus the block.
  await page.locator('.react-flow__edge').first().click();
  await page.keyboard.press('Delete');
  await page.getByRole('button', { name: 'Compile scene' }).click();
  await expect.soft(page.locator('.code-issues button').first()).toBeVisible();
});

test('F54 F56 F57 F58 F60 F61 F65 F67 F78 F79 F80 F109 F110: preview, quality, render, history, storage, logs and toasts', async ({ page }) => {
  await freshStarter(page, unique('Render story'));
  // F67: unsaved projects have no history yet.
  await dockTab(page, 'History').click();
  await expect.soft(page.getByText('Save this project to keep render history')).toBeVisible();
  await saveProject(page);
  // F79: toasts can be dismissed.
  await page.getByRole('button', { name: 'Dismiss' }).click();
  await expect.soft(toast(page)).toHaveCount(0);

  // F54: a still at the playhead.
  await page.getByRole('button', { name: 'Preview frame', exact: true }).click();
  await expect.soft(page.getByRole('img', { name: /^Manim still frame/ })).toBeVisible({ timeout: 200_000 });
  await expect.soft(page.locator('.preview-controls')).toContainText(/0\.00s · \d+\.\d\ds/);

  // F56
  await page.getByLabel('Render quality').selectOption('production');
  await expect.soft(page.locator('.preview-quality')).toContainText('1080p export');
  await page.getByLabel('Render quality').selectOption('preview');
  await expect.soft(page.locator('.preview-quality')).toContainText('480p preview');

  // F57 + F78: a started render shows its progress in the preview panel, keeps the dock tab, and can be cancelled.
  await page.getByRole('button', { name: 'Render scene' }).click();
  await expect.soft(dockTab(page, 'History')).toHaveClass(/active/);
  const cancel = page.locator('.preview-controls').getByRole('button', { name: 'Cancel' });
  if (await cancel.isVisible({ timeout: 10_000 }).catch(() => false)) {
    await cancel.click();
    await dockTab(page, 'Logs').click();
    await expect.soft(page.locator('.dock-actions .job-chip')).toHaveText('cancelled', { timeout: 30_000 });
  }
  await dockTab(page, 'Timeline').click();

  // F58, F60, F65: a full render plays, downloads and appears in history.
  const renderAgain = await page.getByRole('button', { name: 'Render scene' }).click({ timeout: 20_000 }).then(() => true, () => false);
  expect.soft(renderAgain, 'Render is available again after cancelling a render').toBe(true);
  if (!renderAgain) {
    await page.reload();
    await page.getByRole('button', { name: 'Render scene' }).click();
  }
  await expect.soft(toast(page)).toHaveText('Render finished. MP4 artifact verified.', { timeout: 180_000 });
  await expect.soft(page.locator('.preview-stage video')).toBeVisible();
  await expect.soft(page.getByRole('link', { name: 'Download MP4' })).toBeVisible();
  await expect.soft(page.getByRole('link', { name: 'Manifest' })).toBeVisible();
  // A finished render leaves the dock where it was; the raw console stays one click away.
  await expect.soft(dockTab(page, 'Timeline')).toHaveClass(/active/);
  await dockTab(page, 'Logs').click();
  await expect.soft(page.locator('.dock-actions .job-chip')).toHaveText('succeeded');
  await dockTab(page, 'Timeline').click();
  await page.getByLabel('Timeline playhead').fill('1.5');
  await expect.poll(() => page.locator('.preview-stage video').evaluate((video: HTMLVideoElement) => video.currentTime)).toBeCloseTo(1.5, 0);
  await dockTab(page, 'History').click();
  await page.getByRole('button', { name: 'Refresh history' }).click();
  await expect.soft(page.locator('.render-history-list > *').first()).toBeVisible();

  // F61: editing marks the output stale.
  await node(page, 'Circle').click();
  const radius = page.getByRole('spinbutton', { name: /^radius/i }).first();
  await radius.fill('1.5');
  await radius.press('Tab');
  await expect.soft(page.getByText('STALE OUTPUT')).toBeVisible();

  // F80: every dock tab opens its panel.
  for (const tab of ['Timeline', 'History', 'Assets', 'Code', 'AI Search', 'Logs']) {
    await dockTab(page, tab).click();
    await expect.soft(dockTab(page, tab)).toHaveClass(/active/);
  }

  // F110: Storage in History lists this project's MP4; F109: deleting the render frees it.
  await dockTab(page, 'History').click();
  const storage = page.getByRole('region', { name: 'Storage' });
  await expect.soft(storage).toContainText(/MP4s \d/);
  await storage.locator('summary', { hasText: /Stored MP4s \(\d+\)/ }).click();
  const projectName = await page.getByLabel('Project name').inputValue();
  const storedMp4 = storage.locator('li').filter({ hasText: projectName });
  await expect.soft(storedMp4).toHaveCount(1);
  const finished = page.locator('.render-history-row').filter({ has: page.locator('.job-chip', { hasText: 'Render complete' }) });
  const rowsBefore = await page.locator('.render-history-row').count();
  page.once('dialog', (dialog) => {
    expect.soft(dialog.message()).toContain('Its MP4, manifest and logs are removed. This cannot be undone.');
    void dialog.accept();
  });
  await finished.first().getByRole('button', { name: /^Delete render from / }).click();
  await expect.soft(toast(page)).toHaveText(/^Deleted the render and freed \d/);
  await expect.soft(page.locator('.render-history-row')).toHaveCount(rowsBefore - 1);
  await expect.soft(storedMp4).toHaveCount(0);
  await expect.soft(page.locator('.preview-stage video')).toHaveCount(0);
});

test('F68 F69: upload, download and delete an asset', async ({ page }) => {
  await freshStarter(page, unique('Assets story'));
  await dockTab(page, 'Assets').click();
  await expect.soft(page.getByText('Save this project to add assets.')).toBeVisible();
  await expect.soft(page.getByRole('button', { name: 'Upload asset' })).toBeDisabled();
  await saveProject(page);
  await page.locator('.assets-heading input[type="file"]').setInputFiles({ name: 'notes.txt', mimeType: 'text/plain', buffer: Buffer.from('hello assets') });
  await expect.soft(toast(page)).toHaveText('Uploaded notes.txt.');
  const row = page.locator('.asset-row').filter({ hasText: 'notes.txt' });
  await expect.soft(row).toContainText('text/plain');
  const href = await row.locator('a').getAttribute('href');
  expect.soft((await page.request.get(href!)).ok()).toBe(true);
  await page.getByRole('button', { name: 'Delete notes.txt' }).click();
  await expect.soft(toast(page)).toHaveText('Asset removed from the project.');
  await expect.soft(row).toHaveCount(0);
});

test('F72 F73 F76: AI search without a model', async ({ page }) => {
  await freshStarter(page);
  await dockTab(page, 'AI Search').click();
  const prompt = page.getByPlaceholder('e.g. graph a parabola, move a dot, gravity…');
  await prompt.fill('fade the circle in');
  await page.getByRole('button', { name: 'Suggest animations' }).click();
  const results = page.locator('.search-results > *');
  await expect.soft(results.first()).toBeVisible();
  const health = await (await page.request.get('/api/health')).json() as { llmConfigured?: boolean; semanticRetrievalConfigured?: boolean };
  if (!health.llmConfigured) {
    await expect.soft(page.getByRole('button', { name: 'Generate graph' })).toBeDisabled();
    await expect.soft(page.getByRole('button', { name: 'Create animation' })).toBeDisabled();
  }
  if (!health.semanticRetrievalConfigured) await expect.soft(page.getByRole('button', { name: /Build search index/ })).toHaveCount(0);
  // Locally the knowledge index is yours to refresh; hosted mode hides it (e2e/hosted-lifecycle.spec.ts).
  await expect.soft(page.getByRole('button', { name: 'Refresh Manim docs' })).toBeVisible();
});

// --- Pipeline panel states. The API is mocked in the browser so each server state is shown deterministically. ---

type RunPatch = Record<string, unknown>;

async function mockPipeline(page: Page, finalRun: (runId: string) => RunPatch, options: { failFirstStart?: boolean } = {}) {
  const starts: Array<{ runId: string; ok: boolean }> = [];
  const stops: string[] = [];
  await page.route('**/api/health', async (route) => {
    const real = await (await route.fetch()).json();
    await route.fulfill({ json: { ...real, llmConfigured: true, llmModel: 'mock-model', llmModelVerified: true } });
  });
  let runId = '';
  await page.route('**/api/ai/pipeline-runs', async (route) => {
    runId = (route.request().postDataJSON() as { runId: string }).runId;
    if (options.failFirstStart && !starts.length) {
      starts.push({ runId, ok: false });
      await route.fulfill({ status: 503, json: { detail: 'Busy' } });
      return;
    }
    starts.push({ runId, ok: true });
    await route.fulfill({ status: 202, json: { id: runId, status: 'storyboarding', mode: 'pipeline', pipeline: { repairs: [], autoFixes: [], stage: 'storyboarding', beats: [], log: [] } } });
  });
  await page.route('**/api/ai/proposal-runs/*', async (route) => {
    if (route.request().method() !== 'GET') return route.fallback();
    await route.fulfill({ json: { id: runId, mode: 'pipeline', ...finalRun(runId) } });
  });
  await page.route('**/api/ai/proposal-runs/*/stop', async (route) => {
    stops.push(route.request().url());
    await route.fulfill({ json: { id: runId, mode: 'pipeline', status: 'cancelled' } });
  });
  return { starts, stops };
}

const STORYBOARD = {
  schemaVersion: 'm2m.msir.v1', title: 'Mock lesson', learningGoal: 'See a slope.', audience: 'Test',
  beats: [{ id: 'b1', title: 'Draw the curve', narration: 'Draw it.', durationSeconds: 1, objects: [], actions: [], claims: [{ id: 'b1_c1', kind: 'derivative', statement: "f'(x) = 2x" }] },
    { id: 'b2', title: 'Name the slope', narration: 'Name it.', durationSeconds: 1, objects: [], actions: [], claims: [{ id: 'b2_c1', kind: 'other', statement: 'The slope is 2' }] }],
};

async function startMockRun(page: Page) {
  await page.goto('/');
  await page.getByRole('button', { name: 'New project' }).click();
  await dockTab(page, 'AI Search').click();
  await page.getByPlaceholder('e.g. graph a parabola, move a dot, gravity…').fill('Explain the derivative of x squared');
  await page.getByRole('button', { name: 'Create animation' }).click();
  return page.getByRole('region', { name: 'AI animation pipeline' });
}

test('F100 F101 F104: claim outcomes, a partial lesson and the repair re-check are shown', async ({ page }) => {
  await mockPipeline(page, () => ({
    status: 'failed', failureStatus: 422,
    pipeline: {
      repairs: [], autoFixes: [], stage: 'inspecting', storyboard: STORYBOARD, log: [], renders: ['job-1', 'job-2'],
      beats: [
        { id: 'b1', title: 'Draw the curve', status: 'lowered', claims: [{ id: 'b1_c1', kind: 'derivative', statement: "f'(x) = 2x", checkNodeId: 'check_b1_c1', outcome: 'verified', detail: 'Proved.' }] },
        { id: 'b2', title: 'Name the slope', status: 'failed', detail: 'Invalid block.', claims: [{ id: 'b2_c1', kind: 'other', statement: 'The slope is 2', checkNodeId: null, outcome: 'skipped', detail: 'The beat that makes this claim was not built.' }] },
      ],
      lesson: { status: 'partial', problems: [{ kind: 'beat_dropped', beatId: 'b2', title: 'Name the slope', detail: 'Invalid block.' }], claims: { verified: 1, disproved: 0, unsupported: 0, skipped: 1 } },
      repairChecks: [{ source: 'vision', nodeId: 'label', message: 'Label overlaps the curve.', outcome: 'remains', detail: 'The vision review of the confirming render reports it again.' }],
    },
  }));
  const panel = await startMockRun(page);
  await expect.soft(panel.getByRole('list', { name: 'Claims in Draw the curve' })).toContainText(/f'\(x\) = 2x\s*verified/);
  await expect.soft(panel.getByRole('list', { name: 'Claims in Name the slope' })).toContainText(/The slope is 2\s*skipped/);
  const lesson = panel.getByRole('status', { name: 'Lesson status' });
  await expect.soft(lesson).toContainText('Partial lesson');
  await expect.soft(lesson).toContainText('1 verified · 0 disproved · 0 not checked · 1 skipped');
  await expect.soft(lesson).toContainText('Beat “Name the slope” was not built: Invalid block.');
  await expect.soft(panel).toContainText('REPAIR RE-CHECK');
  await expect.soft(panel).toContainText(/still there · Label overlaps the curve/);
});

test('F101: a lesson whose final review still flags a problem needs review', async ({ page }) => {
  await mockPipeline(page, () => ({
    status: 'failed', failureStatus: 422,
    pipeline: {
      repairs: [], autoFixes: [], stage: 'inspecting', storyboard: STORYBOARD, log: [], beats: [],
      lesson: { status: 'flagged', problems: [{ kind: 'review_flagged', source: 'vision', nodeId: null, type: 'layout', time: 10, detail: 'A second parabola appears beside the axes.' }],
        claims: { verified: 0, disproved: 0, unsupported: 2, skipped: 0 } },
    },
  }));
  const panel = await startMockRun(page);
  const lesson = panel.getByRole('status', { name: 'Lesson status' });
  await expect.soft(lesson).toContainText('Lesson needs review');
  await expect.soft(lesson).toContainText('Final review: A second parabola appears beside the axes.');
});

test('F102: Cancel stops the run; a run that timed out says so', async ({ page }) => {
  let state: RunPatch = { status: 'rendering_preview', pipeline: { repairs: [], autoFixes: [], stage: 'rendering_preview', storyboard: STORYBOARD, beats: [], log: [] } };
  const { stops } = await mockPipeline(page, () => state);
  const panel = await startMockRun(page);
  await expect(panel).toBeVisible();
  await panel.getByRole('button', { name: 'Cancel' }).click();
  await expect.soft(panel).toContainText('The run was cancelled.');
  await expect.poll(() => stops.length).toBe(1);

  state = { status: 'budget_exhausted', failureStatus: 408, pipeline: { repairs: [], autoFixes: [], stage: 'rendering_preview', storyboard: STORYBOARD, beats: [], log: [] } };
  await page.getByRole('button', { name: 'Create animation' }).click();
  await expect.soft(panel).toContainText('The run timed out.');
  await expect.soft(toast(page)).not.toContainText('model budget');
});

test('F103: a start that failed with 503 is retried with the same run ID', async ({ page }) => {
  const { starts } = await mockPipeline(page, () => ({ status: 'storyboarding', pipeline: { repairs: [], autoFixes: [], stage: 'storyboarding', storyboard: STORYBOARD, beats: [], log: [] } }), { failFirstStart: true });
  const panel = await startMockRun(page);
  await expect.soft(panel).toBeVisible({ timeout: 10_000 });
  await expect.poll(() => starts.length).toBe(2);
  expect.soft(starts[0].runId).toBe(starts[1].runId);
});
