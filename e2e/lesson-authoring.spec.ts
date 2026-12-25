import { expect, test, type Page } from '@playwright/test';
import { addBlock, choose, edges, menuButton, node, openBlocks, renderAndReadFrame } from './catalog-helpers';

const blocks = (page: Page) => page.locator('.react-flow__node:not([data-id^="chapter:"])');
const animate = async (page: Page, name: string) => {
  await page.locator('.tag-animate').click();
  await page.getByRole('menuitem', { name, exact: true }).click();
};
const bluePixels = (frame: Buffer, top: number, bottom: number, width: number) => {
  let hits = 0;
  for (let i = top * width * 3; i < bottom * width * 3; i += 3) if (frame[i + 2] > frame[i] + 60) hits++;
  return hits;
};

test('builds a lesson from an empty graph: wired blocks, a followed value, a placed title and a reusable block', async ({ page }, testInfo) => {
  await page.goto('/');
  await expect(menuButton(page, 'Open')).toBeEnabled();
  await choose(page, 'File', 'New project');
  await expect(blocks(page)).toHaveCount(0);

  // Filters narrow the list, and a new block is wired to the selected one and put on the timeline.
  await openBlocks(page);
  const filters = page.getByRole('group', { name: 'Filter blocks' });
  const results = async () => Number((await page.locator('.tree').getByRole('status').innerText()).match(/\d+/)?.[0]);
  await filters.getByRole('button', { name: '2D' }).click();
  const flat = await results();
  await filters.getByRole('button', { name: 'No LaTeX' }).click();
  expect(await results()).toBeLessThan(flat);
  await filters.getByRole('button', { name: 'No LaTeX' }).click();
  await filters.getByRole('button', { name: '2D' }).click();
  await addBlock(page, 'circle', 'Circle');
  await addBlock(page, 'create', 'Create', { wired: true });
  await expect(edges(page)).toHaveCount(1);
  await expect(page.getByLabel('Create duration')).toHaveCount(1);
  await addBlock(page, 'counter', 'Number Tracker');
  await addBlock(page, 'animate number tracker', 'Animate Number Tracker', { wired: true });
  await expect(edges(page)).toHaveCount(2);
  await page.getByRole('spinbutton', { name: /target/i }).first().fill('6');

  // The radius follows the tracker through an expression.
  await node(page, 'Circle').click();
  await page.getByRole('button', { name: 'Let Radius follow another block' }).click();
  await page.getByRole('menuitem', { name: 'Number Tracker' }).click();
  await page.getByLabel('Expression for Radius').fill('1 + 0.5*sin(t)');
  await expect(page.locator('.fx-now')).toContainText('=');

  // A title: animated from the toolbar of the selection, then dragged to the top, where it snaps to the middle.
  await addBlock(page, 'text', 'Text');
  await page.getByRole('textbox', { name: 'Text', exact: true }).fill('A breathing circle');
  await animate(page, 'Write');
  await expect(node(page, 'Write')).toHaveCount(1);
  await page.getByLabel('Timeline playhead').fill('3');
  await expect(page.getByLabel('Approximate geometry at 3.00 seconds', { exact: true })).toBeVisible();
  await node(page, 'Text').click();
  const stage = await page.locator('svg.stage-overlay').boundingBox();
  if (!stage) throw new Error('The stage must be visible');
  const at = (x: number, y: number) => [stage.x + stage.width * (x / 14.222 + .5), stage.y + stage.height * (.5 - y / 8)] as const;
  await page.mouse.move(...at(.3, 0));
  await page.mouse.down();
  await page.mouse.move(...at(1, 1.5), { steps: 5 });
  await page.mouse.move(...at(.36, 3), { steps: 5 });
  await expect(page.locator('.stage-snap')).not.toHaveCount(0);
  await page.mouse.up();
  await expect(page.getByRole('spinbutton', { name: 'x', exact: true })).toHaveValue('0');
  await expect.poll(async () => Number(await page.getByRole('spinbutton', { name: 'y', exact: true }).inputValue())).toBeGreaterThan(2.8);
  await animate(page, 'Fade out');
  await expect(blocks(page)).toHaveCount(7);

  // Tidy layout leaves no block on top of another.
  await choose(page, 'Edit', 'Clear selection');
  await page.getByRole('button', { name: 'Tidy layout' }).click();
  await expect.poll(() => page.evaluate(() => {
    const boxes = [...document.querySelectorAll('.react-flow__node')].map((item) => item.getBoundingClientRect());
    return boxes.flatMap((a, i) => boxes.slice(i + 1).filter((b) => a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom)).length;
  })).toBe(0);

  // The title and its animations become a chapter, then one block that can be used again with another text.
  const name = `Title card ${Date.now().toString(36)}`;
  await node(page, 'Text').click();
  await node(page, 'Write').click({ modifiers: ['Control'] });
  await node(page, 'Fade Out').click({ modifiers: ['Control'] });
  await page.getByRole('button', { name: 'New chapter' }).click();
  await page.locator('.chapter-head').first().hover({ position: { x: 30, y: 8 } });
  await page.getByRole('button', { name: /^Make .* a reusable block$/ }).click();
  await page.getByLabel('Name', { exact: true }).fill(name);
  await page.getByRole('button', { name: 'Make block' }).last().click();
  await expect(page.locator('.chapter.macro')).toHaveCount(1);
  await (await openBlocks(page)).fill(name);
  await page.locator('.saved-graph-insert').filter({ hasText: name }).click();
  await expect(page.locator('.chapter.macro')).toHaveCount(2);
  await page.getByRole('complementary', { name: 'Properties' }).getByLabel('Text', { exact: true }).fill('That is all');
  await page.keyboard.press('Tab');
  await expect(page.getByRole('region', { name: 'Scene check' })).toContainText('No problems found');

  const frame = await renderAndReadFrame(page, testInfo.outputPath('lesson.mp4'), 4.8, 480, 270);
  // The second title stands in the top quarter, the circle in the middle of the frame.
  expect(bluePixels(frame, 10, 65, 480)).toBeGreaterThan(40);
  expect(bluePixels(frame, 100, 170, 480)).toBeGreaterThan(60);
});
