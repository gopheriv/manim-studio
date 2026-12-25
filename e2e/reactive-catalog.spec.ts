import { expect, test } from '@playwright/test';
import { addBlock, choose, connect, edges, fitGraph, menuButton, node, openExample, previewTimelineEnd, readVideoFrame, renderAndReadFrame } from './catalog-helpers';

test('only animates mutable trackers and exports the measured path of a calculated value', async ({ page }, testInfo) => {
  await page.goto('/');
  await expect(menuButton(page, 'Open')).toBeEnabled();
  await openExample(page, 'Trackers · Trace a moving point');
  const calc = node(page, 'Calculated Tracker');
  await expect(calc).toBeVisible();
  await addBlock(page, 'between moving points', 'Interpolate Moving Points', { in: ['Trackers', 'Motion Paths'] });
  await fitGraph(page);
  const trackerInput = node(page, 'Interpolate Moving Points').locator('.react-flow__handle.target[data-handleid="tracker"]');
  const previous = await edges(page).count();
  await connect(page, node(page, 'Tracked Parametric Point').locator('.react-flow__handle.source').first(), trackerInput);
  await expect(edges(page)).toHaveCount(previous);
  await connect(page, calc.locator('.react-flow__handle.source').first(), trackerInput);
  await expect(edges(page)).toHaveCount(previous + 1);

  await openExample(page, 'Trackers · Trace a moving point');
  // The old copy stays on screen until the new one is created; act only on the fresh copy.
  await expect(page.getByRole('status').filter({ hasText: 'Opening example' })).toBeHidden();
  await expect(edges(page)).toHaveCount(previous);
  await calc.click();
  const expression = page.getByRole('textbox', { name: 'Formula', exact: true });
  await expect(expression).toHaveValue('2*a');
  await expression.fill('a');
  await expression.press('Tab');
  await choose(page, 'File', 'Save project');
  await expect(page.getByText('Saved', { exact: true })).toBeVisible();
  await page.reload();
  await calc.click();
  await expect(expression).toHaveValue('a');
  await previewTimelineEnd(page, 3);
  await page.screenshot({ path: testInfo.outputPath('trace-preview.png') });
  const mp4 = testInfo.outputPath('calculated-trace.mp4');
  const final = await renderAndReadFrame(page, mp4, 2.8);
  const early = readVideoFrame(mp4, 0.25, 320, 180);
  const start = (90 * 320 + 205) * 3;
  // Above the middle of the dot, where the traced path ends and may lie on top of it.
  const end = (62 * 320 + 141) * 3;
  const bend = (67 * 320 + 184) * 3;
  expect(early[start] - early[start + 2]).toBeGreaterThan(35);
  expect(final[end] - final[end + 2]).toBeGreaterThan(35);
  expect(final[bend + 2] - final[bend]).toBeGreaterThan(50);
});
