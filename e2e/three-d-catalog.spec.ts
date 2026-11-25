import { test, expect } from '@playwright/test';
import { connect, edges, node, previewTimelineEnd, readVideoFrame, renderAndReadFrame } from './catalog-helpers';

function pointCenter(frame: Buffer, width: number) {
  let x = 0, y = 0, count = 0;
  for (let i = 0; i < frame.length; i += 3) {
    if (frame[i] > frame[i + 1] + 36 && frame[i + 2] > frame[i + 1] + 16 && frame[i] > 132) {
      const index = i / 3;
      x += index % width;
      y += Math.floor(index / width);
      count++;
    }
  }
  expect(count, 'The pink 3D point is visible').toBeGreaterThan(20);
  return [x / count, y / count] as const;
}

test('adds 3D coordinate blocks and exports an orbit that visibly moves a stationary point', async ({ page }, testInfo) => {
  test.setTimeout(360_000);
  await page.goto('/');
  const example = page.getByLabel('Load example');
  await expect(example).toBeEnabled();
  await example.selectOption({ label: 'Geometry · Circle transformation' });
  await expect(node(page, 'Circle')).toBeVisible();
  const categories = page.getByRole('tablist', { name: 'Component categories' });
  await categories.getByRole('tab', { name: '3D & Camera' }).click();
  const search = page.getByPlaceholder('Find a block or lesson…');
  await search.fill('point in space');
  const pointItem = page.getByRole('button', { name: /^3D Point Place a sphere/ });
  await expect(pointItem).toContainText('Needs 3D Axes');
  await pointItem.click();
  await search.fill('x y z axes');
  await page.getByRole('button', { name: /^3D Axes Build an x/ }).click();
  await categories.getByRole('tab', { name: 'Geometry', exact: true }).click();
  await search.fill('axes');
  await page.getByRole('button', { name: /^Axes Create a coordinate system/ }).click();
  await page.locator('.react-flow__controls-fitview').click();
  const target = node(page, '3D Point').locator('.react-flow__handle.target[data-handleid="axes"]');
  const baseline = await edges(page).count();
  await connect(page, node(page, 'Axes').locator('.react-flow__handle.source').first(), target);
  await expect(edges(page)).toHaveCount(baseline);
  await connect(page, node(page, '3D Axes').locator('.react-flow__handle.source').first(), target);
  await expect(edges(page)).toHaveCount(baseline + 1);
  await categories.getByRole('tab', { name: '3D & Camera' }).click();
  await page.getByRole('tablist', { name: 'Component subcategories' }).getByRole('tab', { name: 'Camera' }).click();
  await search.fill('camera orbit');
  await page.getByRole('button', { name: /^Move 3D Camera Animate the camera/ }).click();
  await expect(page.getByLabel('Move 3D Camera duration')).toBeVisible();

  await example.selectOption({ label: '3D · Orbit a vector in space' });
  await expect(page.getByLabel('Project name')).toHaveValue('3D · Orbit a vector in space (editable copy)');
  await node(page, '3D Point').click();
  const axis = (name: string) => page.getByRole('spinbutton', { name: `Position ${name}`, exact: true });
  await expect(axis('x')).toHaveValue('1');
  await expect(axis('y')).toHaveValue('1');
  await expect(axis('z')).toHaveValue('2');
  await axis('x').fill('2');
  await axis('z').fill('2.5');
  await axis('z').press('Tab');
  await page.getByRole('button', { name: 'Save project' }).click();
  await expect(page.getByText('Saved', { exact: true })).toBeVisible();
  const name = await page.getByLabel('Project name').inputValue();
  await page.reload();
  await expect(page.getByLabel('Project name')).toHaveValue(name);
  await node(page, '3D Point').click();
  await expect(axis('x')).toHaveValue('2');
  await expect(axis('y')).toHaveValue('1');
  await expect(axis('z')).toHaveValue('2.5');

  await previewTimelineEnd(page, 2.5, 180_000);
  await page.screenshot({ path: testInfo.outputPath('3d-orbit-preview.png') });
  const mp4 = testInfo.outputPath('3d-orbit.mp4');
  const width = 480, height = 270;
  const after = pointCenter(await renderAndReadFrame(page, mp4, 2.25, width, height), width);
  const before = pointCenter(readVideoFrame(mp4, 1.1, width, height), width);
  expect(Math.hypot(after[0] - before[0], after[1] - before[1])).toBeGreaterThan(8);
});
