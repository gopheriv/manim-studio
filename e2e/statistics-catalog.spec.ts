import { test, expect } from '@playwright/test';
import { addBlock, choose, connect, edges, fitGraph, menuButton, node, openExample, previewTimelineEnd, renderAndReadFrame } from './catalog-helpers';

test('browses data blocks and renders an edited histogram through the editor', async ({ page, request }, testInfo) => {
  await page.goto('/');
  await expect(menuButton(page, 'Open')).toBeEnabled();
  await openExample(page, 'Geometry · Circle transformation');
  await expect(node(page, 'Circle')).toBeVisible();
  await addBlock(page, 'bin counts', 'Histogram', { in: ['Statistics & Data', 'Distributions'], needs: '2D Axes or Number Plane' });
  await expect(node(page, 'Histogram')).toHaveCount(1);
  await addBlock(page, 'axes', 'Axes');
  await fitGraph(page);
  const target = node(page, 'Histogram').locator('.react-flow__handle.target[data-handleid="axes"]');
  const count = await edges(page).count();
  await connect(page, node(page, 'Circle').locator('.react-flow__handle.source').first(), target);
  await expect(edges(page)).toHaveCount(count);
  await connect(page, node(page, 'Axes').locator('.react-flow__handle.source').first(), target);
  await expect(edges(page)).toHaveCount(count + 1);

  await openExample(page, 'Statistics · Bin observations');
  await expect(node(page, 'Histogram')).toHaveCount(1);
  await node(page, 'Histogram').click();
  const bins = page.getByLabel('Bins', { exact: true });
  await expect(bins).toHaveValue('4');
  await bins.fill('5');
  await choose(page, 'File', 'Save project');
  await expect(page.getByText('Saved', { exact: true })).toBeVisible();
  const name = await page.getByLabel('Project name').inputValue();
  const projects = await (await request.get('/api/projects')).json();
  const persisted = projects.find((project: { name: string }) => project.name === name);
  expect(persisted.graph.nodes.find((item: { componentId: string }) => item.componentId === 'statistics.histogram').parameters.bins).toBe(5);
  await page.reload();
  await expect(page.getByLabel('Project name')).toHaveValue(name);
  await node(page, 'Histogram').click();
  await expect(page.getByLabel('Bins', { exact: true })).toHaveValue('5');

  await previewTimelineEnd(page, 2);
  await page.screenshot({ path: testInfo.outputPath('histogram-preview.png') });
  const lastFrame = await renderAndReadFrame(page, testInfo.outputPath('histogram.mp4'), 1.7);
  let blue = 0;
  for (let i = 0; i < lastFrame.length; i += 3) {
    if (lastFrame[i + 2] > lastFrame[i] + 35 && lastFrame[i + 2] > lastFrame[i + 1] + 10 && lastFrame[i + 2] > 110) blue++;
  }
  expect(blue).toBeGreaterThan(200);
});
