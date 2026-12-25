import { execFileSync } from 'node:child_process';
import { expect, type Locator, type Page } from '@playwright/test';

export const node = (page: Page, name: string) => page.locator('.react-flow__node').filter({ hasText: new RegExp(`^${name}`) });
export const edges = (page: Page) => page.locator('.react-flow__edge');

/** The menus of the top bar. Examples and projects are under Open, scenes under Scene. */
type MenuName = 'File' | 'Edit' | 'View' | 'Open' | 'Scene';
const escaped = (text: string) => text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
const exactly = (text: string) => new RegExp(`^${escaped(text)}$`);

export const menuButton = (page: Page, menu: MenuName) => page.getByRole('navigation', { name: 'Menu' }).getByRole('button', { name: menu, exact: true });

/** Opens a menu and returns its items, or those whose label is `item`. */
export async function menuItems(page: Page, menu: MenuName, item?: string | RegExp) {
  const button = menuButton(page, menu);
  if (await button.getAttribute('aria-expanded') !== 'true') await button.click();
  const items = page.getByRole('menu', { name: menu, exact: true }).locator('[role^="menuitem"]');
  return item === undefined ? items : items.filter({ has: page.locator('.grow', { hasText: typeof item === 'string' ? exactly(item) : item }) });
}

export async function choose(page: Page, menu: MenuName, item: string | RegExp) {
  await (await menuItems(page, menu, item)).last().click();
}

/** Opens a small unsaved scene to edit: a circle that is drawn and then moved. */
export async function openCircleScene(page: Page) {
  await page.locator('input[type="file"][accept="application/json,.json"]').setInputFiles('e2e/fixtures/circle-scene.json');
  await expect(page.locator('.react-flow__node')).toHaveCount(3);
}

export const openExample = (page: Page, name: string) => choose(page, 'Open', name);

/** Opens a saved project by its ID. The menu lists projects by name in the order of the API, and marks those with unsaved changes. */
export async function openProject(page: Page, id: string) {
  const projects = await (await page.request.get('/api/projects?summary=true')).json() as Array<{ id: string; name: string }>;
  const name = projects.find((project) => project.id === id)!.name;
  const same = projects.filter((project) => project.name === name).findIndex((project) => project.id === id);
  await (await menuItems(page, 'Open', new RegExp(`^${escaped(name)}( · unsaved changes)?$`))).nth(same).click();
}

export async function chooseQuality(page: Page, quality: 'Preview' | 'Production') {
  await page.getByRole('button', { name: 'Render quality' }).click();
  await page.getByRole('menu', { name: 'Render quality' }).getByRole('menuitemcheckbox', { name: quality }).click();
}

const rail = (page: Page, name: 'Blocks' | 'Ask') => page.getByRole('navigation', { name: 'Side panels' }).getByRole('button', { name, exact: true });

export async function openAsk(page: Page) {
  if (await rail(page, 'Ask').getAttribute('aria-pressed') !== 'true') await rail(page, 'Ask').click();
}

/** Opens the Blocks drawer and returns its search field. */
export async function openBlocks(page: Page) {
  if (await rail(page, 'Blocks').getAttribute('aria-pressed') !== 'true') await rail(page, 'Blocks').click();
  return page.getByRole('textbox', { name: 'Search blocks' });
}

export const blockItem = (page: Page, name: string) => page.locator('.leaf').filter({ has: page.locator('.grow', { hasText: exactly(name) }) });

/** Opens a category of the Blocks drawer and returns its list, or the list of one of its groups. */
export async function browseBlocks(page: Page, category: string, group?: string) {
  await (await openBlocks(page)).fill('');
  const head = page.locator('.tree').getByRole('button', { name: new RegExp(`^${escaped(category)}\\s*\\d+$`) });
  if (await head.getAttribute('aria-expanded') !== 'true') await head.click();
  const list = page.getByRole('group', { name: category, exact: true }).first();
  return group ? list.getByRole('group', { name: group, exact: true }) : list;
}

/**
 * Adds a block by searching for it. `in` also checks that it is listed under that category (and group), `needs` that
 * it names the inputs it requires, and `dropAt` drags it to that part of the graph instead of clicking it.
 * A new block is wired to the selected one, so nothing stays selected first unless `wired` asks for that.
 */
export async function addBlock(page: Page, search: string, name: string, options: { in?: [category: string, group?: string]; needs?: string; dropAt?: [number, number]; wired?: boolean } = {}) {
  if (!options.wired && await page.locator('.react-flow__node.selected').count()) await choose(page, 'Edit', 'Clear selection');
  if (options.in) await expect((await browseBlocks(page, ...options.in)).locator(blockItem(page, name))).toBeVisible();
  const field = await openBlocks(page);
  await field.fill(search);
  const item = blockItem(page, name);
  if (options.needs) await expect(item).toHaveAttribute('title', new RegExp(`Needs .*${escaped(options.needs)}`));
  if (options.dropAt) {
    const pane = page.locator('.react-flow__pane');
    const bounds = await pane.boundingBox();
    if (!bounds) throw new Error('The graph must be visible before dropping a block');
    await item.dragTo(pane, { targetPosition: { x: bounds.width * options.dropAt[0], y: bounds.height * options.dropAt[1] } });
  } else {
    await item.click();
  }
  await field.fill('');
}

/** Fit and an opening drawer move the graph for a moment. Waits until it stands still. */
async function graphStandsStill(page: Page) {
  const viewport = page.locator('.react-flow__viewport').first();
  let last: string | null = null;
  let still = 0;
  await expect.poll(async () => {
    const before = last;
    last = await viewport.getAttribute('style');
    still = last === before ? still + 1 : 0;
    return still;
  }, { intervals: [120] }).toBeGreaterThan(1);
}

/** Brings every block into view. */
export async function fitGraph(page: Page) {
  await graphStandsStill(page);
  const fit = page.getByRole('button', { name: 'Fit', exact: true });
  if (await fit.isDisabled()) return; // Already framed.
  await fit.click();
  await graphStandsStill(page);
}

export async function connect(page: Page, source: Locator, target: Locator) {
  await graphStandsStill(page);
  const [from, to] = await Promise.all([source.boundingBox({ timeout: 10_000 }), target.boundingBox({ timeout: 10_000 })]);
  if (!from || !to) throw new Error('Both graph handles must be visible');
  await page.mouse.move(from.x + from.width / 2, from.y + from.height / 2);
  await page.mouse.down();
  await page.mouse.move(to.x + to.width / 2, to.y + to.height / 2, { steps: 18 });
  await page.mouse.up();
}

export async function previewTimelineEnd(page: Page, duration: number, timeout = 90_000) {
  await page.getByLabel('Timeline playhead').press('End');
  const [frameResponse] = await Promise.all([
    page.waitForResponse((response) => response.url().endsWith('/api/graphs/preview-frame'), { timeout }),
    page.getByRole('button', { name: 'Preview frame', exact: true }).click(),
  ]);
  expect(frameResponse.ok(), frameResponse.ok() ? undefined : await frameResponse.text()).toBe(true);
  expect(Number(frameResponse.headers()['x-preview-time'])).toBe(duration);
  await expect(page.getByLabel('Timeline playhead')).toHaveValue(String(duration));
  const preview = page.getByRole('img', { name: /^Manim still frame/ });
  await expect(preview).toBeVisible();
  await expect.poll(() => preview.evaluate((img: HTMLImageElement) => img.naturalWidth)).toBeGreaterThan(0);
}

export async function renderAndReadFrame(page: Page, mp4: string, at: number, width = 320, height = 180) {
  await page.getByRole('button', { name: 'Render scene' }).click();
  const downloadLink = page.getByRole('link', { name: 'Download MP4' });
  await expect(downloadLink).toBeVisible({ timeout: 110_000 });
  const [download] = await Promise.all([page.waitForEvent('download'), downloadLink.click()]);
  await download.saveAs(mp4);
  execFileSync('ffmpeg', ['-v', 'error', '-i', mp4, '-f', 'null', '-'], { timeout: 30_000 });
  return readVideoFrame(mp4, at, width, height);
}

export function readVideoFrame(mp4: string, at: number, width: number, height: number) {
  const frame = execFileSync('ffmpeg', [
    '-v', 'error', '-ss', String(at), '-i', mp4, '-frames:v', '1',
    '-vf', `scale=${width}:${height}`, '-f', 'rawvideo', '-pix_fmt', 'rgb24', 'pipe:1',
  ], { timeout: 30_000 });
  expect(frame).toHaveLength(width * height * 3);
  return frame;
}
