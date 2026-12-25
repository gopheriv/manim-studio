import { test, expect } from '@playwright/test';
import { addBlock, choose, connect, edges, fitGraph, menuButton, node, openExample, previewTimelineEnd, renderAndReadFrame } from './catalog-helpers';

test('wires a network traversal, saves a different start vertex, and exports the visit labels', async ({ page }, testInfo) => {
  await page.goto('/');
  await expect(menuButton(page, 'Open')).toBeEnabled();
  await openExample(page, 'Geometry · Circle transformation');
  await expect(node(page, 'Circle')).toBeVisible();
  await addBlock(page, 'breadth first search', 'Breadth First Traversal', { in: ['Discrete Math & Networks', 'Traversal'], needs: 'Network Graph' });
  await addBlock(page, 'undirected graph', 'Undirected Network', { in: ['Discrete Math & Networks', 'Graph Structures'] });
  await fitGraph(page);

  const graphInput = node(page, 'Breadth First Traversal').locator('.react-flow__handle.target[data-handleid="graph"]');
  const initial = await edges(page).count();
  await connect(page, node(page, 'Circle').locator('.react-flow__handle.source').first(), graphInput);
  await expect(edges(page)).toHaveCount(initial);
  await connect(page, node(page, 'Undirected Network').locator('.react-flow__handle.source').first(), graphInput);
  await expect(edges(page)).toHaveCount(initial + 1);

  await openExample(page, 'Networks · Visit vertices in layers');
  await node(page, 'Breadth First Traversal').click();
  const start = page.getByRole('spinbutton', { name: 'Start vertex', exact: true });
  await expect(start).toHaveValue('1');
  await start.fill('3');
  await choose(page, 'File', 'Save project');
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
