import { test, expect } from '@playwright/test';
import { addBlock, choose, connect, edges, fitGraph, menuButton, node, openExample, previewTimelineEnd, readVideoFrame, renderAndReadFrame } from './catalog-helpers';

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
  await expect(menuButton(page, 'Open')).toBeEnabled();
  await openExample(page, 'Geometry · Circle transformation');
  await expect(node(page, 'Circle')).toBeVisible();
  await addBlock(page, 'point in space', '3D Point', { in: ['3D & Camera'], needs: '3D Axes' });
  await addBlock(page, 'x y z axes', '3D Axes', { in: ['3D & Camera'] });
  await addBlock(page, 'axes', 'Axes', { in: ['Geometry'] });
  await fitGraph(page);
  const target = node(page, '3D Point').locator('.react-flow__handle.target[data-handleid="axes"]');
  const baseline = await edges(page).count();
  await connect(page, node(page, 'Axes').locator('.react-flow__handle.source').first(), target);
  await expect(edges(page)).toHaveCount(baseline);
  await connect(page, node(page, '3D Axes').locator('.react-flow__handle.source').first(), target);
  await expect(edges(page)).toHaveCount(baseline + 1);
  await addBlock(page, 'camera orbit', 'Move 3D Camera', { in: ['3D & Camera', 'Camera'] });
  await expect(page.getByLabel('Move 3D Camera duration')).toBeVisible();

  await openExample(page, '3D · Orbit a vector in space');
  await expect(page.getByLabel('Project name')).toHaveValue('3D · Orbit a vector in space (editable copy)');
  await node(page, '3D Point').click();
  const axis = (name: string) => page.getByRole('spinbutton', { name: `Position ${name}`, exact: true });
  await expect(axis('x')).toHaveValue('1');
  await expect(axis('y')).toHaveValue('1');
  await expect(axis('z')).toHaveValue('2');
  await axis('x').fill('2');
  await axis('z').fill('2.5');
  await axis('z').press('Tab');
  await choose(page, 'File', 'Save project');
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
