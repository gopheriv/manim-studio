import { expect, test } from '@playwright/test';
import { connect, edges, node, previewTimelineEnd, readVideoFrame, renderAndReadFrame } from './catalog-helpers';

test('only animates mutable trackers and exports the measured path of a calculated value', async ({ page }, testInfo) => {
  await page.goto('/');
  const example = page.getByLabel('Load example');
  await expect(example).toBeEnabled();
  await example.selectOption({ label: 'Trackers · Trace a moving point' });
  const calc = node(page, 'Calculated Tracker');
  await expect(calc).toBeVisible();
  await page.getByRole('tablist', { name: 'Component categories' }).getByRole('tab', { name: 'Trackers', exact: true }).click();
  await page.getByRole('tablist', { name: 'Component subcategories' }).getByRole('tab', { name: 'Motion Paths', exact: true }).click();
  await page.getByPlaceholder('Find a block or lesson…').fill('between moving points');
  await page.getByRole('button', { name: /^Interpolate Moving Points Use a tracker/ }).click();
  await page.locator('.react-flow__controls-fitview').click();
  const trackerInput = node(page, 'Interpolate Moving Points').locator('.react-flow__handle.target[data-handleid="tracker"]');
  const previous = await edges(page).count();
  await connect(page, node(page, 'Tracked Parametric Point').locator('.react-flow__handle.source').first(), trackerInput);
  await expect(edges(page)).toHaveCount(previous);
  await connect(page, calc.locator('.react-flow__handle.source').first(), trackerInput);
  await expect(edges(page)).toHaveCount(previous + 1);

  await example.selectOption({ label: 'Trackers · Trace a moving point' });
  // The old copy stays on screen until the new one is created; act only on the fresh copy.
  await expect(page.getByRole('status').filter({ hasText: 'Opening example' })).toBeHidden();
  await expect(edges(page)).toHaveCount(previous);
  await calc.click();
  const expression = page.getByRole('textbox', { name: 'Formula', exact: true });
  await expect(expression).toHaveValue('2*a');
  await expression.fill('a');
  await expression.press('Tab');
  await page.getByRole('button', { name: 'Save project' }).click();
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
  const end = (65 * 320 + 141) * 3;
  const bend = (67 * 320 + 184) * 3;
  expect(early[start] - early[start + 2]).toBeGreaterThan(35);
  expect(final[end] - final[end + 2]).toBeGreaterThan(35);
  expect(final[bend + 2] - final[bend]).toBeGreaterThan(50);
});
