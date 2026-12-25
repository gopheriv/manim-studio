import { expect, test } from '@playwright/test';
import { addBlock, choose, menuButton, openExample } from './catalog-helpers';

test('scrubs approximate geometry without rendering and falls back for native effects', async ({ page }, testInfo) => {
  const rendering: string[] = [];
  page.on('request', (request) => {
    if (request.method() === 'POST' && /\/api\/(renders|graphs\/preview-frame)$/.test(new URL(request.url()).pathname)) {
      rendering.push(request.url());
    }
  });
  await page.goto('/');
  await expect(menuButton(page, 'Open')).toBeEnabled();
  await openExample(page, 'Animation · Overlap motion and style');
  await page.getByLabel('Preview mode').selectOption('approximate');
  await page.getByLabel('Timeline playhead').fill('0.45');
  let canvas = page.getByLabel('Approximate geometry at 0.45 seconds', { exact: true });
  await expect(canvas).toBeVisible();
  const bluePixels = await canvas.evaluate((element) => {
    const target = element as HTMLCanvasElement;
    const rgb = target.getContext('2d')!.getImageData(0, 0, target.width, target.height).data;
    let hits = 0;
    for (let i = 0; i < rgb.length; i += 4) if (rgb[i + 2] > rgb[i] + 80) hits++;
    return hits;
  });
  expect(bluePixels).toBeGreaterThan(300);
  await page.getByLabel('Timeline playhead').fill('2.8');
  canvas = page.getByLabel('Approximate geometry at 2.80 seconds', { exact: true });
  await expect(canvas).toBeVisible();
  const warmAtEnd = await canvas.evaluate((element) => {
    const target = element as HTMLCanvasElement;
    const x = Math.round(target.width * (.5 + 3 / 14.222));
    return Array.from(target.getContext('2d')!.getImageData(x, Math.round(target.height / 2), 1, 1).data);
  });
  expect(warmAtEnd[0]).toBeGreaterThan(warmAtEnd[2] + 60);
  await expect(page.getByText('2.80s · Approximate geometry', { exact: true })).toBeVisible();
  const stage = await page.locator('.preview-stage').boundingBox();
  const label = await page.getByText('2.80s · Approximate geometry', { exact: true }).boundingBox();
  expect(label!.y + label!.height).toBeLessThan(stage!.y + stage!.height);
  await page.screenshot({ path: testInfo.outputPath('fast-geometry-preview.png') });
  expect(rendering).toEqual([]);
  // A 3D scene is drawn from its camera, which moves with the playhead.
  await openExample(page, '3D · Orbit a vector in space');
  const seen = async (time: string) => {
    await page.getByLabel('Timeline playhead').fill(time);
    const view = page.getByLabel(`Approximate geometry at ${Number(time).toFixed(2)} seconds`, { exact: true });
    await expect(view).toBeVisible();
    return view.evaluate((element) => {
      const target = element as HTMLCanvasElement;
      return [...target.getContext('2d')!.getImageData(0, 0, target.width, target.height).data];
    });
  };
  const before = await seen('1.1');
  const after = await seen('2.1');
  expect(before.filter((value, index) => Math.abs(value - after[index]) > 40).length).toBeGreaterThan(300);
  await expect(page.getByText('Manim preview required', { exact: true })).toHaveCount(0);

  // A block that only Manim can draw says so.
  await choose(page, 'File', 'New project');
  await expect(page.locator('.react-flow__node')).toHaveCount(0);
  await page.getByLabel('Timeline playhead').fill('0');
  await addBlock(page, 'paragraph', 'Paragraph');
  await addBlock(page, 'fade in', 'Fade In', { wired: true });
  await expect(page.locator('.react-flow__edge')).toHaveCount(1);
  await page.getByLabel('Timeline playhead').fill('0.9');
  await expect(page.getByText('Manim preview required', { exact: true })).toBeVisible();
  await expect(page.getByText('Move 3D Camera needs a Manim frame.', { exact: true })).toBeVisible();
  await expect(page.getByText('Use Preview frame to render this scene.')).toBeVisible();
  expect(rendering).toEqual([]);
  await page.getByRole('button', { name: 'Preview frame', exact: true }).click();
  await expect(page.getByLabel('Preview mode')).toHaveValue('manim');
  await expect(page.getByRole('img', { name: /^Manim still frame/ })).toBeVisible({ timeout: 120_000 });
  expect(rendering).toHaveLength(1);
});

test('locates a crossing object and updates approximate framing when scrubbing', async ({ page }, testInfo) => {
  await page.goto('/');
  await expect(menuButton(page, 'Open')).toBeEnabled();
  await openExample(page, 'Animation · Overlap motion and style');
  await page.getByLabel('Preview mode').selectOption('approximate');
  const shift = page.locator('.react-flow__node[data-id="shift"]');
  await shift.focus();
  await shift.press('Enter');
  await page.getByRole('spinbutton', { name: 'Shift x', exact: true }).fill('12');
  const playhead = page.getByLabel('Timeline playhead');
  await playhead.fill('1.7');
  const framing = page.getByRole('button', { name: /^Framing/ });
  await expect(framing).toHaveText('Framing (1)');
  await framing.click();
  const report = page.getByRole('dialog', { name: 'Approximate framing' });
  await expect(report).toContainText('1.70s');
  await expect(report).toContainText('Crosses frame edge');
  await report.getByRole('button', { name: 'Select Dot', exact: true }).click();
  await expect(page.locator('.react-flow__node[data-id="moving_dot"]')).toHaveClass(/\bselected\b/);
  await expect(report).toBeHidden();
  await playhead.fill('2');
  await framing.click();
  await expect(report).toContainText('Outside frame');
  await page.screenshot({ path: testInfo.outputPath('approximate-framing.png') });
  await page.keyboard.press('Escape');
  await playhead.fill('0.45');
  await expect(framing).toHaveText('Framing');
  await framing.click();
  await expect(report).toContainText('Inside frame');
  await expect(page.getByLabel('Preview mode')).toHaveValue('approximate');
});
