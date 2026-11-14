import { expect, test, type Page } from '@playwright/test';
import { connect, edges, node, previewTimelineEnd, renderAndReadFrame } from './catalog-helpers';

test.use({ viewport: { width: 1600, height: 1000 } });

async function loadExample(page: Page, name: string) {
  const picker = page.getByLabel('Load example');
  await expect(picker).toBeEnabled();
  await picker.selectOption({ label: name });
}

async function addBlock(page: Page, category: string, searchText: string, name: RegExp, subcategory?: string, dropAt?: [number, number]) {
  await page.getByRole('tablist', { name: 'Component categories' }).getByRole('tab', { name: category, exact: true }).click();
  if (subcategory) await page.getByRole('tablist', { name: 'Component subcategories' }).getByRole('tab', { name: subcategory, exact: true }).click();
  await page.getByPlaceholder('Find a block or lesson…').fill(searchText);
  const block = page.getByRole('button', { name });
  if (!dropAt) {
    await block.click();
  } else {
    const pane = page.locator('.react-flow__pane');
    const bounds = await pane.boundingBox();
    if (!bounds) throw new Error('The graph canvas must be visible before dropping a block');
    await block.dragTo(pane, { targetPosition: { x: bounds.width * dropAt[0], y: bounds.height * dropAt[1] } });
  }
}

async function fitGraph(page: Page) {
  await page.locator('.react-flow__controls-fitview').click();
  await page.locator('.react-flow__controls-zoomout').click();
}

const out = (page: Page, name: string) => node(page, name).locator('.react-flow__handle.source').first();
const input = (page: Page, name: string, handle = 'object') => node(page, name).locator(`.react-flow__handle.target[data-handleid="${handle}"]`);

async function saveAndReload(page: Page) {
  await page.getByRole('button', { name: 'Save project' }).click();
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
  await addBlock(page, 'Geometry', 'dashed line', /^Dashed Line Draw a line/, 'Paths & Constructions');
  await addBlock(page, 'Layout & Styling', 'set color', /^Set Color Set the color/, 'Arrange and Style');
  await addBlock(page, 'Animation', 'fade in', /^Fade In Fade an object/);
  await fitGraph(page);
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
  await addBlock(page, 'Plotting & Calculus', 'riemann rectangles', /^Riemann Rectangles Approximate a signed integral/, 'Calculus', [0.06, 0.52]);
  await expect(node(page, 'Riemann Rectangles')).toBeVisible();
  await addBlock(page, 'Animation', 'fade in', /^Fade In Fade an object/, undefined, [0.06, 0.78]);
  await expect(node(page, 'Fade In')).toBeVisible();
  await fitGraph(page);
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
  await addBlock(page, 'Text', 'box a term', /^Box a Term Draw an outline/, undefined, [0.61, 0.19]);
  await fitGraph(page);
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
