import { test, expect } from '@playwright/test';
import { connect, edges, node, previewTimelineEnd, renderAndReadFrame } from './catalog-helpers';

test('browses data blocks and renders an edited histogram through the editor', async ({ page, request }, testInfo) => {
  await page.goto('/');
  const example = page.getByLabel('Load example');
  await expect(example).toBeEnabled();
  await example.selectOption({ label: 'Geometry · Circle transformation' });
  await expect(node(page, 'Circle')).toBeVisible();
  const categories = page.getByRole('tablist', { name: 'Component categories' });
  await categories.getByRole('tab', { name: 'Statistics & Data' }).click();
  await page.getByRole('tablist', { name: 'Component subcategories' }).getByRole('tab', { name: 'Distributions' }).click();
  const search = page.getByPlaceholder('Find a block or lesson…');
  await search.fill('bin counts');
  const histogramItem = page.getByRole('button', { name: /^Histogram Bin numeric samples/ });
  await expect(histogramItem).toContainText('Needs 2D Axes or Number Plane');
  await histogramItem.click();
  await expect(node(page, 'Histogram')).toHaveCount(1);
  await categories.getByRole('tab', { name: 'All', exact: true }).click();
  await search.fill('axes');
  await page.getByRole('button', { name: /^Axes Create a coordinate system/ }).click();
  await page.locator('.react-flow__controls-fitview').click();
  const target = node(page, 'Histogram').locator('.react-flow__handle.target[data-handleid="axes"]');
  const count = await edges(page).count();
  await connect(page, node(page, 'Circle').locator('.react-flow__handle.source'), target);
  await expect(edges(page)).toHaveCount(count);
  await connect(page, node(page, 'Axes').locator('.react-flow__handle.source'), target);
  await expect(edges(page)).toHaveCount(count + 1);

  await example.selectOption({ label: 'Statistics · Bin observations' });
  await expect(node(page, 'Histogram')).toHaveCount(1);
  await node(page, 'Histogram').click();
  const bins = page.getByLabel('bins', { exact: true });
  await expect(bins).toHaveValue('4');
  await bins.fill('5');
  await page.getByRole('button', { name: 'Save project' }).click();
  await expect(page.getByText('Saved', { exact: true })).toBeVisible();
  const name = await page.getByLabel('Project name').inputValue();
  const projects = await (await request.get('/api/projects')).json();
  const persisted = projects.find((project: { name: string }) => project.name === name);
  expect(persisted.graph.nodes.find((item: { componentId: string }) => item.componentId === 'statistics.histogram').parameters.bins).toBe(5);
  await page.reload();
  await expect(page.getByLabel('Project name')).toHaveValue(name);
  await node(page, 'Histogram').click();
  await expect(page.getByLabel('bins', { exact: true })).toHaveValue('5');

  await previewTimelineEnd(page, 2);
  await page.screenshot({ path: testInfo.outputPath('histogram-preview.png') });
  const lastFrame = await renderAndReadFrame(page, testInfo.outputPath('histogram.mp4'), 1.7);
  let blue = 0;
  for (let i = 0; i < lastFrame.length; i += 3) {
    if (lastFrame[i + 2] > lastFrame[i] + 35 && lastFrame[i + 2] > lastFrame[i + 1] + 10 && lastFrame[i + 2] > 110) blue++;
  }
  expect(blue).toBeGreaterThan(200);
});
