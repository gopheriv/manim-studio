import { execFileSync } from 'node:child_process';
import { expect, type Locator, type Page } from '@playwright/test';

export const node = (page: Page, name: string) => page.locator('.react-flow__node').filter({ hasText: new RegExp(`^${name}`) });
export const edges = (page: Page) => page.locator('.react-flow__edge');

export async function connect(page: Page, source: Locator, target: Locator) {
  const [from, to] = await Promise.all([source.boundingBox({ timeout: 10_000 }), target.boundingBox({ timeout: 10_000 })]);
  if (!from || !to) throw new Error('Both graph handles must be visible');
  await page.mouse.move(from.x + from.width / 2, from.y + from.height / 2);
  await page.mouse.down();
  await page.mouse.move(to.x + to.width / 2, to.y + to.height / 2, { steps: 18 });
  await page.mouse.up();
}

export async function previewTimelineEnd(page: Page, duration: number, timeout = 90_000) {
  await page.getByLabel('Timeline playhead').press('End');
  const [frameResponse] = await Promise.all([
    page.waitForResponse((response) => response.url().endsWith('/api/graphs/preview-frame'), { timeout }),
    page.getByRole('button', { name: 'Preview frame', exact: true }).click(),
  ]);
  expect(frameResponse.ok(), frameResponse.ok() ? undefined : await frameResponse.text()).toBe(true);
  expect(Number(frameResponse.headers()['x-preview-time'])).toBe(duration);
  await expect(page.getByLabel('Timeline playhead')).toHaveValue(String(duration));
  const preview = page.getByRole('img', { name: /^Manim still frame/ });
  await expect(preview).toBeVisible();
  await expect.poll(() => preview.evaluate((img: HTMLImageElement) => img.naturalWidth)).toBeGreaterThan(0);
}

export async function renderAndReadFrame(page: Page, mp4: string, at: number, width = 320, height = 180) {
  await page.getByRole('button', { name: 'Render scene' }).click();
  const downloadLink = page.getByRole('link', { name: 'Download MP4' });
  await expect(downloadLink).toBeVisible({ timeout: 110_000 });
  const [download] = await Promise.all([page.waitForEvent('download'), downloadLink.click()]);
  await download.saveAs(mp4);
  execFileSync('ffmpeg', ['-v', 'error', '-i', mp4, '-f', 'null', '-'], { timeout: 30_000 });
  return readVideoFrame(mp4, at, width, height);
}

export function readVideoFrame(mp4: string, at: number, width: number, height: number) {
  const frame = execFileSync('ffmpeg', [
    '-v', 'error', '-ss', String(at), '-i', mp4, '-frames:v', '1',
    '-vf', `scale=${width}:${height}`, '-f', 'rawvideo', '-pix_fmt', 'rgb24', 'pipe:1',
  ], { timeout: 30_000 });
  expect(frame).toHaveLength(width * height * 3);
  return frame;
}
