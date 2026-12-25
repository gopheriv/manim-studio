import { test, expect } from '@playwright/test';
import { addBlock, choose, connect, edges, fitGraph, menuButton, node, openExample, previewTimelineEnd, renderAndReadFrame } from './catalog-helpers';

test('connects a typed vector, saves a new projection direction, and exports the resulting arrow', async ({ page }, testInfo) => {
  await page.goto('/');
  await expect(menuButton(page, 'Open')).toBeEnabled();
  await openExample(page, 'Geometry · Circle transformation');
  await expect(node(page, 'Circle')).toBeVisible();
  await addBlock(page, 'perpendicular component', 'Project a Vector', { in: ['Algebra', 'Vector Diagrams'], needs: 'Direction Vector' });
  await addBlock(page, 'ordered pair', 'Vector Coordinates', { in: ['Algebra', 'Values'] });
  await fitGraph(page);
  const input = node(page, 'Project a Vector').locator('.react-flow__handle.target[data-handleid="direction"]');
  const previous = await edges(page).count();
  await connect(page, node(page, 'Circle').locator('.react-flow__handle.source').first(), input);
  await expect(edges(page)).toHaveCount(previous);
  await connect(page, node(page, 'Vector Coordinates').locator('.react-flow__handle.source').first(), input);
  await expect(edges(page)).toHaveCount(previous + 1);

  await openExample(page, 'Linear Algebra · Project a vector');
  const direction = page.locator('.react-flow__node[data-id="direction"]');
  await direction.click();
  const x = page.getByRole('spinbutton', { name: 'Coordinates x', exact: true });
  const y = page.getByRole('spinbutton', { name: 'Coordinates y', exact: true });
  await expect(x).toHaveValue('2');
  await expect(y).toHaveValue('0');
  await x.fill('8');
  await expect(page.getByText('Each coordinate must be at most 6.')).toBeVisible();
  // An out-of-range coordinate never reaches the scene; leaving the field restores the last accepted value.
  await x.press('Tab');
  await expect(x).toHaveValue('2');
  await y.fill('1');
  await y.press('Tab');
  await choose(page, 'File', 'Save project');
  await expect(page.getByText('Saved', { exact: true })).toBeVisible();
  const name = await page.getByLabel('Project name').inputValue();
  await page.reload();
  await expect(page.getByLabel('Project name')).toHaveValue(name);
  await direction.click();
  await expect(x).toHaveValue('2');
  await expect(y).toHaveValue('1');

  await previewTimelineEnd(page, 2);
  await page.screenshot({ path: testInfo.outputPath('vector-projection-preview.png') });
  const frame = await renderAndReadFrame(page, testInfo.outputPath('vector-projection.mp4'), 1.5, 480, 270);
  // The projection of (2, 2.5) onto (2, 1) ends at (2.6, 1.3), near (328, 91) in this frame.
  let tipPixels = 0;
  for (let y = 82; y <= 100; y++) {
    for (let x = 315; x <= 338; x++) {
      const i = (y * 480 + x) * 3;
      if (frame[i] > frame[i + 2] + 35 && frame[i + 1] > frame[i + 2] + 20 && frame[i] > 110) tipPixels++;
    }
  }
  expect(tipPixels).toBeGreaterThan(10);
});
