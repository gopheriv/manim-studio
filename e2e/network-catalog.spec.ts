import { test, expect } from '@playwright/test';
import { connect, edges, node, previewTimelineEnd, renderAndReadFrame } from './catalog-helpers';

test('wires a network traversal, saves a different start vertex, and exports the visit labels', async ({ page }, testInfo) => {
  await page.goto('/');
  const example = page.getByLabel('Load example');
  await expect(example).toBeEnabled();
  await example.selectOption({ label: 'Geometry · Circle transformation' });
  await expect(node(page, 'Circle')).toBeVisible();
  const categories = page.getByRole('tablist', { name: 'Component categories' });
  await categories.getByRole('tab', { name: 'Discrete Math & Networks' }).click();
  const subcategories = page.getByRole('tablist', { name: 'Component subcategories' });
  await subcategories.getByRole('tab', { name: 'Traversal', exact: true }).click();
  const search = page.getByPlaceholder('Find a block or lesson…');
  await search.fill('breadth first search');
  const traversalItem = page.getByRole('button', { name: /^Breadth First Traversal Label visits/ });
  await expect(traversalItem).toContainText('Needs Network Graph');
  await traversalItem.click();
  await subcategories.getByRole('tab', { name: 'Graph Structures' }).click();
  await search.fill('undirected graph');
  await page.getByRole('button', { name: /^Undirected Network Build a network/ }).click();
  await page.locator('.react-flow__controls-fitview').click();

  const graphInput = node(page, 'Breadth First Traversal').locator('.react-flow__handle.target[data-handleid="graph"]');
  const initial = await edges(page).count();
  await connect(page, node(page, 'Circle').locator('.react-flow__handle.source').first(), graphInput);
  await expect(edges(page)).toHaveCount(initial);
  await connect(page, node(page, 'Undirected Network').locator('.react-flow__handle.source').first(), graphInput);
  await expect(edges(page)).toHaveCount(initial + 1);

  await example.selectOption({ label: 'Networks · Visit vertices in layers' });
  await node(page, 'Breadth First Traversal').click();
  const start = page.getByRole('spinbutton', { name: 'start vertex', exact: true });
  await expect(start).toHaveValue('1');
  await start.fill('3');
  await page.getByRole('button', { name: 'Save project' }).click();
  await expect(page.getByText('Saved', { exact: true })).toBeVisible();
  const name = await page.getByLabel('Project name').inputValue();
  await page.reload();
  await expect(page.getByLabel('Project name')).toHaveValue(name);
  await node(page, 'Breadth First Traversal').click();
  await expect(start).toHaveValue('3');

  await previewTimelineEnd(page, 2);
  await page.screenshot({ path: testInfo.outputPath('network-preview.png') });
  const frame = await renderAndReadFrame(page, testInfo.outputPath('network-traversal.mp4'), 1.6, 480, 270);
  let warm = 0;
  for (let i = 0; i < frame.length; i += 3) {
    if (frame[i] > frame[i + 2] + 35 && frame[i + 1] > frame[i + 2] + 20 && frame[i] > 110) warm++;
  }
  expect(warm).toBeGreaterThan(20);
});
