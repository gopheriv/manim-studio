import { expect, test, type Page } from '@playwright/test';
import { addBlock, choose, connect, edges, fitGraph, menuButton, node, openExample, previewTimelineEnd, renderAndReadFrame } from './catalog-helpers';

test.use({ viewport: { width: 1600, height: 1000 } });

async function loadExample(page: Page, name: string) {
  await expect(menuButton(page, 'Open')).toBeEnabled();
  await openExample(page, name);
}

/** Leaves room around the blocks, so a wire can be dragged between any two of them. */
async function fitWithRoom(page: Page) {
  await fitGraph(page);
  await page.getByRole('button', { name: 'Zoom out' }).click();
}

const out = (page: Page, name: string) => node(page, name).locator('.react-flow__handle.source').first();
const input = (page: Page, name: string, handle = 'object') => node(page, name).locator(`.react-flow__handle.target[data-handleid="${handle}"]`);

async function saveAndReload(page: Page) {
  await choose(page, 'File', 'Save project');
  await expect(page.getByText('Saved', { exact: true })).toBeVisible();
  await page.reload();
}

function redPixels(frame: Buffer) {
  let total = 0;
  for (let i = 0; i < frame.length; i += 3) {
    if (frame[i] > 65 && frame[i] > frame[i + 1] + 25 && frame[i] > frame[i + 2] + 20) total++;
  }
  return total;
}

test('draws and styles a dashed path authored in the browser', async ({ page }, testInfo) => {
  await page.goto('/');
  await loadExample(page, 'Geometry · Circle transformation');
  await addBlock(page, 'dashed line', 'Dashed Line', { in: ['Geometry', 'Paths & Constructions'] });
  await addBlock(page, 'set color', 'Set Color', { in: ['Layout & Styling', 'Arrange and Style'] });
  await addBlock(page, 'fade in', 'Fade In', { in: ['Animation'] });
  await fitWithRoom(page);
  const count = await edges(page).count();
  await connect(page, out(page, 'Create'), input(page, 'Set Color'));
  await expect(edges(page)).toHaveCount(count);
  await connect(page, out(page, 'Dashed Line'), input(page, 'Set Color'));
  await expect(edges(page)).toHaveCount(count + 1);
  await connect(page, out(page, 'Set Color'), input(page, 'Fade In'));
  await expect(edges(page)).toHaveCount(count + 2);
  await node(page, 'Set Color').click();
  await page.getByLabel('Color', { exact: true }).fill('#ff6850');
  await node(page, 'Dashed Line').click();
  await page.getByRole('spinbutton', { name: 'dash length' }).fill('0.25');
  await saveAndReload(page);
  await node(page, 'Dashed Line').click();
  await expect(page.getByRole('spinbutton', { name: 'dash length' })).toHaveValue('0.25');
  await previewTimelineEnd(page, 3.7);
  const frame = await renderAndReadFrame(page, testInfo.outputPath('styled-dashed-path.mp4'), 3.55);
  expect(redPixels(frame)).toBeGreaterThan(25);
});

test('checks equation and axes capabilities when authoring text and calculus blocks', async ({ page }, testInfo) => {
  await page.goto('/');
  await loadExample(page, 'Algebra · Shift a parabola');
  await addBlock(page, 'riemann rectangles', 'Riemann Rectangles', { in: ['Plotting & Calculus', 'Calculus'], dropAt: [0.06, 0.52] });
  await expect(node(page, 'Riemann Rectangles')).toBeVisible();
  await addBlock(page, 'fade in', 'Fade In', { in: ['Animation'], dropAt: [0.06, 0.78] });
  await expect(node(page, 'Fade In')).toBeVisible();
  await fitWithRoom(page);
  let count = await edges(page).count();
  await connect(page, out(page, 'Function Graph'), input(page, 'Riemann Rectangles', 'axes'));
  await expect(edges(page)).toHaveCount(count);
  await connect(page, out(page, 'Axes'), input(page, 'Riemann Rectangles', 'axes'));
  await expect(edges(page)).toHaveCount(count + 1);
  await connect(page, out(page, 'Riemann Rectangles'), input(page, 'Fade In'));
  await expect(edges(page)).toHaveCount(count + 2);
  await node(page, 'Riemann Rectangles').click();
  await page.getByRole('spinbutton', { name: 'Rectangle width', exact: true }).fill('0.25');
  await page.getByLabel('Color', { exact: true }).fill('#ff6850');
  await saveAndReload(page);
  await node(page, 'Riemann Rectangles').click();
  await expect(page.getByRole('spinbutton', { name: 'Rectangle width', exact: true })).toHaveValue('0.25');
  await previewTimelineEnd(page, 7);
  const frame = await renderAndReadFrame(page, testInfo.outputPath('riemann-rectangles.mp4'), 6.85);
  expect(redPixels(frame)).toBeGreaterThan(100);

  await loadExample(page, 'Algebra · Highlight a product term');
  await addBlock(page, 'box a term', 'Box a Term', { in: ['Text'], dropAt: [0.61, 0.19] });
  await fitWithRoom(page);
  count = await edges(page).count();
  await connect(page, out(page, 'Highlight Formula Term'), input(page, 'Box a Term', 'equation'));
  await expect(edges(page)).toHaveCount(count);
  await connect(page, out(page, 'Matchable Math Terms'), input(page, 'Box a Term', 'equation'));
  await expect(edges(page)).toHaveCount(count + 1);
  await loadExample(page, 'Algebra · Highlight a product term');
  await node(page, 'Highlight Formula Term').click();
  await page.getByRole('spinbutton', { name: 'Term', exact: true }).fill('2');
  await saveAndReload(page);
  await node(page, 'Highlight Formula Term').click();
  await expect(page.getByRole('spinbutton', { name: 'Term', exact: true })).toHaveValue('2');
  await previewTimelineEnd(page, 2);
  await page.screenshot({ path: testInfo.outputPath('boxed-math-term.png') });
  const boxed = await renderAndReadFrame(page, testInfo.outputPath('highlighted-math-term.mp4'), 1.75);
  let highlightPixels = 0;
  for (let i = 0; i < boxed.length; i += 3) {
    if (boxed[i] > boxed[i + 2] + 35 && boxed[i + 1] > boxed[i + 2] + 20) highlightPixels++;
  }
  expect(highlightPixels).toBeGreaterThan(20);
});
