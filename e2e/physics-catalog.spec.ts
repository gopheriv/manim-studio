import { expect, test } from '@playwright/test';
import { connect, edges, node, previewTimelineEnd, renderAndReadFrame } from './catalog-helpers';

test('finds typed force blocks and exports the resultant at the edited endpoint', async ({ page }, testInfo) => {
  await page.goto('/');
  const example = page.getByLabel('Load example');
  await expect(example).toBeEnabled();
  await example.selectOption({ label: 'Geometry · Circle transformation' });
  await expect(node(page, 'Circle')).toBeVisible();
  await page.getByRole('tablist', { name: 'Component categories' }).getByRole('tab', { name: 'Physics', exact: true }).click();
  const subcategories = page.getByRole('tablist', { name: 'Component subcategories' });
  await subcategories.getByRole('tab', { name: 'Forces and Work', exact: true }).click();
  const search = page.getByPlaceholder('Find a block or lesson…');
  await search.fill('sum forces');
  const item = page.getByRole('button', { name: /^Net Force Add the vectors/ });
  await expect(item).toContainText('Applied Forces');
  await item.click();
  await subcategories.getByRole('tab', { name: 'All', exact: true }).click();
  await search.fill('Force Vector');
  await page.getByRole('button', { name: /^Force Vector \(N\) Provide a constant/ }).click();
  await page.locator('.react-flow__controls-fitview').click();
  const forceInput = node(page, 'Net Force').locator('.react-flow__handle.target[data-handleid="forces"]');
  const previous = await edges(page).count();
  await connect(page, node(page, 'Circle').locator('.react-flow__handle.source').first(), forceInput);
  await expect(edges(page)).toHaveCount(previous);
  await connect(page, node(page, 'Force Vector').locator('.react-flow__handle.source').first(), forceInput);
  await expect(edges(page)).toHaveCount(previous + 1);

  await example.selectOption({ label: 'Physics · Add two forces' });
  const secondForce = page.locator('.react-flow__node[data-id="force_b"]');
  await secondForce.click();
  const y = page.getByRole('spinbutton', { name: 'y', exact: true });
  await expect(y).toHaveValue('4');
  await y.fill('1');
  await y.press('Tab');
  await page.getByRole('button', { name: 'Save project' }).click();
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
