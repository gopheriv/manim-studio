import { expect, test } from '@playwright/test';
import { addBlock, choose, connect, edges, fitGraph, menuButton, node, openExample, previewTimelineEnd, renderAndReadFrame } from './catalog-helpers';

test('finds typed force blocks and exports the resultant at the edited endpoint', async ({ page }, testInfo) => {
  await page.goto('/');
  await expect(menuButton(page, 'Open')).toBeEnabled();
  await openExample(page, 'Geometry · Circle transformation');
  await expect(node(page, 'Circle')).toBeVisible();
  await addBlock(page, 'sum forces', 'Net Force', { in: ['Physics', 'Forces and Work'], needs: 'Applied Forces' });
  await addBlock(page, 'Force Vector', 'Force Vector (N)', { in: ['Physics'] });
  await fitGraph(page);
  const forceInput = node(page, 'Net Force').locator('.react-flow__handle.target[data-handleid="forces"]');
  const previous = await edges(page).count();
  await connect(page, node(page, 'Circle').locator('.react-flow__handle.source').first(), forceInput);
  await expect(edges(page)).toHaveCount(previous);
  await connect(page, node(page, 'Force Vector').locator('.react-flow__handle.source').first(), forceInput);
  await expect(edges(page)).toHaveCount(previous + 1);

  await openExample(page, 'Physics · Add two forces');
  const secondForce = page.locator('.react-flow__node[data-id="force_b"]');
  await secondForce.click();
  const y = page.getByRole('spinbutton', { name: 'y', exact: true });
  await expect(y).toHaveValue('4');
  await y.fill('1');
  await y.press('Tab');
  await choose(page, 'File', 'Save project');
  await expect(page.getByText('Saved', { exact: true })).toBeVisible();
  await page.reload();
  await secondForce.click();
  await expect(y).toHaveValue('1');
  await previewTimelineEnd(page, 2);
  await page.screenshot({ path: testInfo.outputPath('resultant-preview.png') });
  const frame = await renderAndReadFrame(page, testInfo.outputPath('net-force.mp4'), 1.5, 480, 270);
  // With F₁=(4,2), F₂=(-2,1), and scale 0.5, the resultant tip is (-1, 0.5).
  let tipPixels = 0;
  for (let row = 113; row <= 127; row++) {
    for (let column = 197; column <= 209; column++) {
      const i = (row * 480 + column) * 3;
      if (frame[i] > 160 && frame[i] > frame[i + 1] + 48 && frame[i + 1] > frame[i + 2] + 18) tipPixels++;
    }
  }
  expect(tipPixels).toBeGreaterThan(5);
});
